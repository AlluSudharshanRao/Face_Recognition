from __future__ import annotations

import asyncio
import hashlib
import io
import logging
import time
import uuid
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import LockError, RedisError

from fr_core.observability.metrics import render_prometheus_metrics
from fr_core.schemas import (
    MAX_CAMERA_NAME_CHARS,
    MAX_DEVICE_ID_CHARS,
    MAX_FRAME_TIMESTAMP_MS,
    MAX_LOCATION_CHARS,
    MAX_VISIT_ID_CHARS,
    NO_NUL_PATTERN,
    FrameIncomingMessage,
)
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import VisitStore
from fr_ingest.auth import require_auth as _require_auth
from fr_ingest.deps import (
    get_app_settings,
    get_idempotency_store,
    get_kafka_producer,
    get_s3_client,
    get_visit_store,
)
from fr_ingest.identities import register_person, router as identities_router
from fr_ingest.idempotency import IdempotencyStore, IdempotentResult
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg, validate_jpeg_bytes
from fr_ingest.logging_setup import configure_logging
from fr_ingest.middleware import RequestContextMiddleware
from fr_ingest.results import fetch_match_outcome, wait_for_match_outcome_async
from fr_ingest.s3_keys import raw_frame_key
from fr_ingest.video import VideoSampleError, sample_video
from fr_ingest.visits import AmbiguousVisitError, fetch_visit_outcome

logger = logging.getLogger("fr_ingest.ingest")
_bearer = HTTPBearer(auto_error=False)


def get_jwt_claims(
    settings: AppSettings = Depends(get_app_settings),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, Any] | None:
    return _require_auth(settings, credentials)


def _assert_device_claim(claims: dict[str, Any] | None, device_id: str) -> None:
    """If the JWT carries device_id, it must match the form field."""
    if not claims:
        return
    claimed = claims.get("device_id")
    if claimed is None:
        return
    if str(claimed) != device_id:
        raise HTTPException(status_code=403, detail="token device_id does not match form device_id")


def _require_tools_register(settings: AppSettings) -> None:
    if not settings.is_tools_register_enabled():
        raise HTTPException(
            status_code=403,
            detail="tools register disabled (set TOOLS_REGISTER_ENABLED=true or AUTH_MODE=disabled)",
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_app_settings()
    configure_logging(settings.log_level)
    logger.info("ingestion service starting", extra={"request_id": "-"})
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="fr-ingest", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(identities_router)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/tools/register")
    def register_webcam_page(settings: AppSettings = Depends(get_app_settings)) -> FileResponse:
        """Laptop webcam capture UI (no admin token in the browser)."""
        _require_tools_register(settings)
        page = Path(__file__).resolve().parent / "static" / "register.html"
        return FileResponse(page, media_type="text/html; charset=utf-8")

    @app.post("/tools/register", status_code=201)
    def register_webcam_submit(
        display_name: str = Form(..., min_length=1, max_length=200, pattern=NO_NUL_PATTERN),
        frame: UploadFile = File(...),
        separate_person: bool = Form(default=False),
        settings: AppSettings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        """Same-origin capture submit when tools register is enabled."""
        _require_tools_register(settings)
        return register_person(
            display_name=display_name, frame=frame, separate_person=separate_person, settings=settings,
        )

    @app.get("/metrics")
    def metrics() -> Response:
        try:
            body, content_type = render_prometheus_metrics()
        except ImportError:
            return Response(
                content=b"# Install observability extras: pip install -e \".[observability]\"\n",
                media_type="text/plain; version=0.0.4",
            )
        return Response(content=body, media_type=content_type)

    @app.get("/ingest/result/{request_id}")
    def ingest_result(
        request_id: str,
        _claims: dict[str, Any] | None = Depends(get_jwt_claims),
    ) -> dict[str, Any]:
        """Poll match outcome for a previously accepted frame (same JWT gate as ingest)."""
        outcome = fetch_match_outcome(request_id)
        if outcome is None:
            return {"request_id": request_id, "match_status": "pending", "matched": False}
        return {"request_id": request_id, **outcome}

    @app.get("/ingest/visit/{visit_id}")
    def get_visit_result(
        visit_id: str,
        device_id: str | None = Query(default=None, description="Device that sent the visit."),
        request_id: str | None = Query(
            default=None, description="A frame of the visit; needed to tell apart visits that reuse an id.",
        ),
        claims: dict[str, Any] | None = Depends(get_jwt_claims),
        visit_store: VisitStore = Depends(get_visit_store),
    ) -> dict[str, Any]:
        """Poll the finalized visit event for a wake-burst visit_id."""
        vid = visit_id.strip()
        if not vid:
            raise HTTPException(status_code=422, detail="visit_id is required")
        if device_id is not None:
            _assert_device_claim(claims, device_id)
        elif claims and claims.get("device_id") is not None:
            device_id = str(claims["device_id"])
        try:
            return fetch_visit_outcome(
                vid, visit_store=visit_store, device_id=device_id, request_id=request_id,
            )
        except AmbiguousVisitError as exc:
            raise HTTPException(
                status_code=409, detail="several devices used this visit_id; pass device_id",
            ) from exc
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Visit store unavailable") from exc

    @app.post("/ingest/video")
    async def ingest_video(
        request: Request,
        device_id: str = Form(..., max_length=MAX_DEVICE_ID_CHARS, pattern=NO_NUL_PATTERN),
        camera_name: str = Form(..., max_length=MAX_CAMERA_NAME_CHARS, pattern=NO_NUL_PATTERN),
        timestamp_ms: int = Form(..., ge=0, le=MAX_FRAME_TIMESTAMP_MS),
        location: str | None = Form(default=None, max_length=MAX_LOCATION_CHARS, pattern=NO_NUL_PATTERN),
        visit_id: str | None = Form(default=None, max_length=MAX_VISIT_ID_CHARS, pattern=NO_NUL_PATTERN),
        wait_seconds: int = Form(default=0, ge=0, le=120),
        video: UploadFile = File(...),
        settings: AppSettings = Depends(get_app_settings),
        claims: dict[str, Any] | None = Depends(get_jwt_claims),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
        visit_store: VisitStore = Depends(get_visit_store),
    ) -> JSONResponse:
        """Accept a short video clip, sample JPEGs, and ingest them as one visit burst."""
        device_id = device_id.strip()
        camera_name = camera_name.strip()
        if not device_id or not camera_name:
            raise HTTPException(status_code=422, detail="device_id and camera_name are required")
        _assert_device_claim(claims, device_id)

        raw = await video.read()
        if len(raw) > settings.video_max_upload_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"video exceeds VIDEO_MAX_UPLOAD_BYTES ({settings.video_max_upload_bytes})",
            )

        filename = (video.filename or "clip.mp4").lower()
        suffix = Path(filename).suffix or ".mp4"
        try:
            sample = await asyncio.to_thread(
                sample_video,
                raw,
                target_fps=settings.video_sample_fps,
                max_frames=min(settings.video_max_frames, settings.visit_max_frames),
                suffix=suffix,
            )
        except VideoSampleError as exc:
            raise HTTPException(status_code=415, detail=str(exc)) from exc

        vid = (visit_id or "").strip() or uuid.uuid4().hex
        for _, jpeg in sample.frames:
            try:
                validate_jpeg_bytes(jpeg, max_bytes=settings.ingest_max_upload_bytes)
            except JpegValidationError as exc:
                raise HTTPException(status_code=415, detail=f"sampled frame invalid: {exc}") from exc

        request_ids = [uuid.uuid4().hex for _ in sample.frames]

        def publish_all() -> list[str]:
            return [
                _publish_jpeg_frame(
                    jpeg_bytes=jpeg,
                    request_id=frame_request_id,
                    device_id=device_id,
                    camera_name=camera_name,
                    timestamp_ms=min(timestamp_ms + offset_ms, MAX_FRAME_TIMESTAMP_MS),
                    location=location,
                    visit_id=vid,
                    visit_end=frame_request_id == request_ids[-1],
                    settings=settings,
                    s3=s3,
                    producer=producer,
                )
                for frame_request_id, (offset_ms, jpeg) in zip(request_ids, sample.frames, strict=True)
            ]

        # In a thread, because a long clip is hundreds of uploads and other requests must go on.
        s3_keys = await asyncio.to_thread(publish_all)

        logger.info(
            "video accepted",
            extra={
                "request_id": request.state.frame_request_id,
                "device_id": device_id,
                "visit_id": vid,
                "frames": len(sample.frames),
            },
        )

        body: dict[str, Any] = {
            "visit_id": vid,
            "frame_count": len(sample.frames),
            "duration_seconds": round(sample.duration_ms / 1000, 1),
            "sampled_every_seconds": round(sample.interval_ms / 1000, 2),
            "request_ids": request_ids,
            "s3_keys": s3_keys,
            "status": "accepted",
        }
        if not sample.complete:
            body["warning"] = "the video ended early or is damaged; only the readable part was checked"
        if wait_seconds > 0:
            visit_outcome = await _wait_for_visit_async(
                vid,
                device_id=device_id,
                request_id=request_ids[0],
                visit_store=visit_store,
                wait_seconds=float(wait_seconds),
            )
            body.update(visit_outcome)
            status = 200 if visit_outcome.get("status") == "finalized" else 202
            return JSONResponse(body, status_code=status)
        return JSONResponse(body, status_code=202)

    @app.post("/ingest/frame")
    async def ingest_frame(
        request: Request,
        device_id: str = Form(..., max_length=MAX_DEVICE_ID_CHARS, pattern=NO_NUL_PATTERN),
        camera_name: str = Form(..., max_length=MAX_CAMERA_NAME_CHARS, pattern=NO_NUL_PATTERN),
        timestamp_ms: int = Form(..., ge=0, le=MAX_FRAME_TIMESTAMP_MS),
        location: str | None = Form(default=None, max_length=MAX_LOCATION_CHARS, pattern=NO_NUL_PATTERN),
        visit_id: str | None = Form(default=None, max_length=MAX_VISIT_ID_CHARS, pattern=NO_NUL_PATTERN),
        visit_end: bool = Form(default=False),
        wait_seconds: int = Form(
            default=0,
            ge=0,
            le=60,
            description="If >0, wait up to N seconds for worker match result before responding.",
        ),
        frame: UploadFile = File(...),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        settings: AppSettings = Depends(get_app_settings),
        claims: dict[str, Any] | None = Depends(get_jwt_claims),
        store: IdempotencyStore = Depends(get_idempotency_store),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
    ) -> JSONResponse:
        device_id = device_id.strip()
        camera_name = camera_name.strip()
        if not device_id or not camera_name:
            raise HTTPException(status_code=422, detail="device_id and camera_name are required")
        if visit_id is not None:
            visit_id = visit_id.strip() or None
        if visit_end and not visit_id:
            raise HTTPException(status_code=422, detail="visit_end requires visit_id")
        _assert_device_claim(claims, device_id)
        if idempotency_key is not None:
            idempotency_key = idempotency_key.strip()
            if not idempotency_key:
                raise HTTPException(status_code=422, detail="Idempotency-Key must not be blank")

        try:
            lock = store.lock(device_id, idempotency_key) if idempotency_key else nullcontext()
            with lock:
                return await _ingest_frame(
                    request=request, frame=frame, device_id=device_id, camera_name=camera_name,
                    timestamp_ms=timestamp_ms, location=location, visit_id=visit_id, visit_end=visit_end,
                    key=idempotency_key,
                    wait_seconds=wait_seconds,
                    settings=settings, store=store, s3=s3, producer=producer,
                )
        except LockError as exc:
            raise HTTPException(status_code=409, detail="Frame upload already in progress") from exc
        except RedisError as exc:
            raise HTTPException(status_code=503, detail="Idempotency store unavailable") from exc

    return app


async def _ingest_frame(
    *, request: Request, frame: UploadFile, device_id: str, camera_name: str,
    timestamp_ms: int, location: str | None, visit_id: str | None, visit_end: bool,
    key: str | None, wait_seconds: int,
    settings: AppSettings,
    store: IdempotencyStore, s3: Any, producer: Any,
) -> JSONResponse:
    cached = store.get(device_id, key) if key else None
    if cached is not None and cached.complete:
        return await _frame_response(cached.request_id, cached.s3_key, wait_seconds=wait_seconds)

    request_id = cached.request_id if cached else request.state.frame_request_id
    log_extra = {"request_id": request_id, "device_id": device_id}
    provisional_key = raw_frame_key(
        device_id=device_id,
        camera_name=camera_name,
        request_id=request_id,
        timestamp_ms=timestamp_ms,
    )

    # Reserve request_id under the idempotency key before JPEG I/O so a crash
    # mid-upload retries with the same id.
    if key and cached is None:
        store.put(
            device_id,
            key,
            IdempotentResult(request_id, provisional_key, complete=False, fingerprint=None),
            settings.ingest_idempotency_ttl_seconds,
        )
        cached = store.get(device_id, key)

    try:
        validated = read_and_validate_jpeg(
            frame.file,
            max_bytes=settings.ingest_max_upload_bytes,
        )
    except JpegValidationError as e:
        raise HTTPException(status_code=415, detail=str(e)) from e

    # Fingerprint includes visit fields via FrameIncomingMessage dump in publish helper.
    provisional_msg = FrameIncomingMessage(
        request_id=request_id,
        device_id=device_id,
        camera_name=camera_name,
        timestamp_ms=timestamp_ms,
        s3_key=provisional_key,
        location=location,
        quality_hints=None,
        visit_id=visit_id,
        visit_end=visit_end,
    )
    fingerprint: str | None = None
    if key:
        fingerprint = hashlib.sha256(
            provisional_msg.model_dump_json().encode() + validated.data
        ).hexdigest()
        if cached and cached.fingerprint and cached.fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="Retry must reuse the original frame and metadata")
        store.put(
            device_id,
            key,
            IdempotentResult(request_id, provisional_key, complete=False, fingerprint=fingerprint),
            settings.ingest_idempotency_ttl_seconds,
        )

    s3_key = _publish_jpeg_frame(
        jpeg_bytes=validated.data,
        request_id=request_id,
        device_id=device_id,
        camera_name=camera_name,
        timestamp_ms=timestamp_ms,
        location=location,
        visit_id=visit_id,
        visit_end=visit_end,
        settings=settings,
        s3=s3,
        producer=producer,
    )

    if key and fingerprint is not None:
        store.put(
            device_id,
            key,
            IdempotentResult(request_id=request_id, s3_key=s3_key, fingerprint=fingerprint),
            settings.ingest_idempotency_ttl_seconds,
        )

    logger.info(
        "frame accepted",
        extra={**log_extra, "s3_key": s3_key, "bytes": validated.size_bytes},
    )
    return await _frame_response(request_id, s3_key, wait_seconds=wait_seconds)


async def _frame_response(request_id: str, s3_key: str, *, wait_seconds: int) -> JSONResponse:
    body: dict[str, Any] = {"request_id": request_id, "s3_key": s3_key}
    if wait_seconds <= 0:
        return JSONResponse(body, status_code=202)

    outcome = await wait_for_match_outcome_async(request_id, wait_seconds=float(wait_seconds))
    body.update(outcome)
    status = 200 if outcome.get("match_status") not in {"timeout", "pending"} else 202
    return JSONResponse(body, status_code=status)


def _publish_jpeg_frame(
    *,
    jpeg_bytes: bytes,
    request_id: str,
    device_id: str,
    camera_name: str,
    timestamp_ms: int,
    location: str | None,
    visit_id: str | None,
    visit_end: bool,
    settings: AppSettings,
    s3: Any,
    producer: Any,
) -> str:
    """Upload one JPEG and publish FrameIncomingMessage; return s3_key."""
    s3_key = raw_frame_key(
        device_id=device_id,
        camera_name=camera_name,
        request_id=request_id,
        timestamp_ms=timestamp_ms,
    )
    msg = FrameIncomingMessage(
        request_id=request_id,
        device_id=device_id,
        camera_name=camera_name,
        timestamp_ms=timestamp_ms,
        s3_key=s3_key,
        location=location,
        quality_hints=None,
        visit_id=visit_id,
        visit_end=visit_end,
    )
    try:
        s3.upload_fileobj(
            Fileobj=io.BytesIO(jpeg_bytes),
            Bucket=settings.s3_bucket_raw,
            Key=s3_key,
            ExtraArgs={"ContentType": "image/jpeg"},
        )
    except Exception as e:  # pragma: no cover
        logger.exception("s3 upload failed", extra={"request_id": request_id, "device_id": device_id})
        raise HTTPException(status_code=502, detail=f"s3 upload failed: {type(e).__name__}") from e

    delivery: list[Any] = []

    def on_delivery(error: Any, _message: Any) -> None:
        delivery.append(error)

    try:
        producer.produce(
            settings.kafka_topic_frames_incoming,
            value=msg.model_dump_json(),
            key=device_id.encode("utf-8"),
            on_delivery=on_delivery,
        )
        producer.flush(10)
        if not delivery or delivery[0] is not None:
            raise RuntimeError(f"Kafka delivery failed: {delivery[0] if delivery else 'timed out'}")
    except Exception as e:  # pragma: no cover
        logger.exception("kafka publish failed", extra={"request_id": request_id, "device_id": device_id})
        raise HTTPException(status_code=502, detail=f"kafka publish failed: {type(e).__name__}") from e
    return s3_key


async def _wait_for_visit_async(
    visit_id: str, *, device_id: str, request_id: str, visit_store: VisitStore, wait_seconds: float,
) -> dict[str, Any]:
    if wait_seconds <= 0:
        return {"status": "pending"}
    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        outcome = await asyncio.to_thread(
            fetch_visit_outcome,
            visit_id,
            visit_store=visit_store,
            device_id=device_id,
            request_id=request_id,
        )
        if outcome.get("status") == "finalized":
            return outcome
        await asyncio.sleep(0.5)
    return {"status": "timeout"}


app = create_app()
