# How to run the ingestion API (Stage 3)

> Stage reference: [stage-3-ingestion.md](../stages/stage-3-ingestion.md)

This runs the FastAPI service that accepts JPEG frame uploads (store in MinIO + Kafka `frames.incoming`), optional match-result wait/poll, and **identity registration** under `/identities*`.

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

With `0.0.0.0`, other devices in your network can reach the API; it logs a warning if the settings are not safe for that. `INGEST_HOST=127.0.0.1` allows only this computer.

## Hardening features

- **JWT auth (optional, `/ingest/frame`):** If `AUTH_MODE=required`, requests must include `Authorization: Bearer <token>`. Optional claim checks: `JWT_AUDIENCE`, `JWT_ISSUER`.
- **Admin token (`/identities*`):** Set `ADMIN_API_TOKEN` and send `X-Admin-Token` (or Bearer). Required when exposing the API off-machine.
- **Idempotency:** Provide `Idempotency-Key` header to safely retry uploads. Responses are cached in Redis for `INGEST_IDEMPOTENCY_TTL_SECONDS`.
- **Upload limits:** JPEG uploads are capped by `INGEST_MAX_UPLOAD_BYTES` and must end with the JPEG EOI marker (`FF D9`).
- **Request limits:** floods and guessed admin tokens are answered with `429` ([details](../configuration.md#request-limits)).
- **Production:** `APP_ENV=prod` refuses to start with [unsafe settings](../configuration.md#settings-for-production).

Health check:

```powershell
curl.exe http://localhost:8000/healthz
```

## Register a person (manual)

```powershell
curl.exe -X POST "http://localhost:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@sample.jpg;type=image/jpeg"
```

LAN / Cloudflare Tunnel: [Register identities](register-identities.md).

## Test an upload (manual)

If you have a sample JPEG at `.\sample.jpg`:

```powershell
curl.exe -X POST "http://localhost:8000/ingest/frame" `
  -F "device_id=dev1" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "location=home" `
  -F "wait_seconds=15" `
  -F "frame=@sample.jpg;type=image/jpeg"
```

Expect HTTP **202** with `request_id` and `s3_key` (or **200** with match fields when `wait_seconds` > 0 and the worker finishes in time).

Optional form fields: `visit_id`, `visit_end` (multi-person wake burst). For a short clip use `POST /ingest/video` (requires OpenCV / `.[ml]`).

Full examples: [Multi-identity visit and video](multi-identity-video.md).

