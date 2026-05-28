# How to run the ingestion API (Stage 3)

> Stage reference: [stage-3-ingestion.md](../stages/stage-3-ingestion.md)

This runs the FastAPI ingestion service that accepts a JPEG upload, stores it in MinIO, and publishes a `FrameIncomingMessage` to Kafka (`frames.incoming`).

## Prerequisites

- Stage 1 local stack running:

```powershell
docker compose -f infra/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File infra/verify-stage1.ps1
```

- `.env` present (copy from `.env.example`) so the ingestion service points at the local stack:

```powershell
copy .env.example .env
```

- Python venv with project installed:

```powershell
.\.venv\Scripts\pip install -e .
```

## Run the API

```powershell
.\.venv\Scripts\python -m fr_ingest
```

Default bind is `0.0.0.0:8000`. Override with:

- `INGEST_HOST`
- `INGEST_PORT`

## Hardening features

- **JWT auth (optional):** If `AUTH_MODE=required`, requests must include `Authorization: Bearer <token>`. Optional claim checks: `JWT_AUDIENCE`, `JWT_ISSUER`.
- **Idempotency:** Provide `Idempotency-Key` header to safely retry uploads. Responses are cached in Redis for `INGEST_IDEMPOTENCY_TTL_SECONDS`.
- **Upload limits:** JPEG uploads are capped by `INGEST_MAX_UPLOAD_BYTES` and must end with the JPEG EOI marker (`FF D9`).

Health check:

```powershell
curl.exe http://localhost:8000/healthz
```

## Test an upload (manual)

If you have a sample JPEG at `.\sample.jpg`:

```powershell
curl.exe -X POST "http://localhost:8000/ingest/frame" `
  -F "device_id=dev1" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "location=home" `
  -F "frame=@sample.jpg;type=image/jpeg"
```

Expect HTTP **202** with JSON containing `request_id` and `s3_key`.

