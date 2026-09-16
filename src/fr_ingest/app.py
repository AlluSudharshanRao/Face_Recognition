from __future__ import annotations

import io
import logging
from typing import Any

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from contextlib import asynccontextmanager

from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_ingest.auth import require_auth as _require_auth
from fr_ingest.deps import (
    get_app_settings,
    get_idempotency_store,
    get_kafka_producer,
    get_s3_client,
)
from fr_ingest.idempotency import IdempotencyStore, IdempotentResult
from fr_ingest.jpeg import JpegValidationError, read_and_validate_jpeg
from fr_ingest.logging_setup import configure_logging
from fr_ingest.middleware import RequestContextMiddleware
from fr_ingest.s3_keys import raw_frame_key
from fr_core.observability.metrics import render_prometheus_metrics

logger = logging.getLogger("fr_ingest.ingest")
_bearer = HTTPBearer(auto_error=False)


def get_jwt_claims(
    settings: AppSettings = Depends(get_app_settings),
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
) -> dict[str, Any] | None:
    return _require_auth(settings, credentials)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_app_settings()
    configure_logging(settings.log_level)
    logger.info("ingestion service starting", extra={"request_id": "-"})
    yield


def create_app() -> FastAPI:
    app = FastAPI(title="fr-ingest", version="0.1.0", lifespan=lifespan)
    app.add_middleware(RequestContextMiddleware)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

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

    @app.post("/ingest/frame", status_code=202)
    async def ingest_frame(
        request: Request,
        device_id: str = Form(...),
        camera_name: str = Form(...),
        timestamp_ms: int = Form(...),
        location: str | None = Form(default=None),
        frame: UploadFile = File(...),
        idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
        settings: AppSettings = Depends(get_app_settings),
        _claims: dict[str, Any] | None = Depends(get_jwt_claims),
        store: IdempotencyStore = Depends(get_idempotency_store),
        s3: Any = Depends(get_s3_client),
        producer: Any = Depends(get_kafka_producer),
    ) -> JSONResponse:
        request_id: str = request.state.request_id
        device_id = device_id.strip()
        camera_name = camera_name.strip()
        if not device_id or not camera_name:
            raise HTTPException(status_code=422, detail="device_id and camera_name are required")
        if timestamp_ms < 0:
            raise HTTPException(status_code=422, detail="timestamp_ms must be non-negative")

        log_extra = {"request_id": request_id, "device_id": device_id}

        if idempotency_key:
            idempotency_key = idempotency_key.strip()
            if not idempotency_key:
                raise HTTPException(status_code=422, detail="Idempotency-Key must not be blank")
            cached = store.get(device_id, idempotency_key)
            if cached is not None:
                logger.info("idempotent replay", extra=log_extra)
                return _accepted(cached.request_id, cached.s3_key)

        try:
            validated = read_and_validate_jpeg(
                frame.file,
                max_bytes=settings.ingest_max_upload_bytes,
            )
        except JpegValidationError as e:
            raise HTTPException(status_code=415, detail=str(e)) from e

        s3_key = raw_frame_key(
            device_id=device_id,
            camera_name=camera_name,
            request_id=request_id,
            timestamp_ms=timestamp_ms,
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

        msg = FrameIncomingMessage(
            request_id=request_id,
            device_id=device_id,
            camera_name=camera_name,
            timestamp_ms=timestamp_ms,
            s3_key=s3_key,
            location=location,
            quality_hints=None,
        )

        try:
            producer.produce(
                settings.kafka_topic_frames_incoming,
                value=msg.model_dump_json(),
                key=device_id.encode("utf-8"),
            )
            remaining = producer.flush(10)
            if remaining:
                raise RuntimeError(f"kafka flush timed out; remaining={remaining}")
        except Exception as e:  # pragma: no cover
            logger.exception("kafka publish failed", extra=log_extra)
            raise HTTPException(status_code=502, detail=f"kafka publish failed: {type(e).__name__}") from e

        if idempotency_key:
            store.put(
                device_id,
                idempotency_key,
                IdempotentResult(request_id=request_id, s3_key=s3_key),
                settings.ingest_idempotency_ttl_seconds,
            )

        logger.info(
            "frame accepted",
            extra={**log_extra, "s3_key": s3_key, "bytes": validated.size_bytes},
        )
        return _accepted(request_id, s3_key)

    return app


def _accepted(request_id: str, s3_key: str) -> JSONResponse:
    return JSONResponse({"request_id": request_id, "s3_key": s3_key}, status_code=202)

app = create_app()
