from __future__ import annotations

import hashlib
import io
import logging
from contextlib import asynccontextmanager, nullcontext
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from redis.exceptions import LockError, RedisError

from fr_core.observability.metrics import render_prometheus_metrics
from fr_core.schemas import MAX_FRAME_TIMESTAMP_MS, FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_ingest.auth import require_auth as _require_auth
from fr_ingest.deps import (
    get_app_settings,
    get_idempotency_store,
    get_kafka_producer,
    get_s3_client,
)
from fr_ingest.identities import register_person, router as identities_router
from fr_ingest.idempotency import IdempotencyStore, IdempotentResult
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_ingest.logging_setup import configure_logging
from fr_ingest.middleware import RequestContextMiddleware
from fr_ingest.results import fetch_match_outcome, wait_for_match_outcome_async
from fr_ingest.s3_keys import raw_frame_key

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
        display_name: str = Form(..., min_length=1, max_length=200),
        frame: UploadFile = File(...),
        settings: AppSettings = Depends(get_app_settings),
    ) -> dict[str, Any]:
        """Same-origin capture submit when tools register is enabled."""
        _require_tools_register(settings)
        return register_person(display_name=display_name, frame=frame, settings=settings)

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
        claims: dict[str, Any] | None = Depends(get_jwt_claims),
    ) -> dict[str, Any]:
        """Return the finalized visit event (if any) for a wake-burst visit_id."""
        _ = claims
        from sqlalchemy import select

        from fr_core.db.models import Event
        from fr_core.visit.aggregate import visit_event_request_id
        from fr_worker.db import session_scope

        vid = visit_id.strip()
        if not vid:
            raise HTTPException(status_code=422, detail="visit_id is required")
        req = visit_event_request_id(vid)
        with session_scope() as session:
            event = session.execute(select(Event).where(Event.request_id == req)).scalar_one_or_none()
            if event is None:
                return {"visit_id": vid, "status": "pending"}
            meta = event.metadata_json if isinstance(event.metadata_json, dict) else {}
            return {
                "visit_id": vid,
                "status": "finalized",
                "event_id": str(event.id),
                "request_id": event.request_id,
                "recognition_status": event.recognition_status.value,
                "matched_identity_id": str(event.matched_identity_id) if event.matched_identity_id else None,
                "confidence": float(event.confidence) if event.confidence is not None else None,
                "summary": meta.get("summary"),
                "identities": meta.get("identities") or [],
                "frame_count": meta.get("frame_count"),
                "unknown_face_sightings": meta.get("unknown_face_sightings"),
                "max_unknowns_in_one_frame": meta.get("max_unknowns_in_one_frame"),
            }

    @app.post("/ingest/frame")
    async def ingest_frame(
        request: Request,
        device_id: str = Form(...),
        camera_name: str = Form(...),
        timestamp_ms: int = Form(..., ge=0, le=MAX_FRAME_TIMESTAMP_MS),
        location: str | None = Form(default=None),
        visit_id: str | None = Form(default=None),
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
    s3_key = raw_frame_key(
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
            IdempotentResult(request_id, s3_key, complete=False, fingerprint=None),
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

    if key:
        fingerprint = hashlib.sha256(msg.model_dump_json().encode() + validated.data).hexdigest()
        if cached and cached.fingerprint and cached.fingerprint != fingerprint:
            raise HTTPException(status_code=409, detail="Retry must reuse the original frame and metadata")
        store.put(
            device_id,
            key,
            IdempotentResult(request_id, s3_key, complete=False, fingerprint=fingerprint),
            settings.ingest_idempotency_ttl_seconds,
        )

    try:
        s3.upload_fileobj(
            Fileobj=io.BytesIO(validated.data),
            Bucket=settings.s3_bucket_raw,
            Key=s3_key,
            ExtraArgs={"ContentType": "image/jpeg"},
        )
    except Exception as e:  # pragma: no cover
        logger.exception("s3 upload failed", extra=log_extra)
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
        logger.exception("kafka publish failed", extra=log_extra)
        raise HTTPException(status_code=502, detail=f"kafka publish failed: {type(e).__name__}") from e

    if key:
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


app = create_app()
