# Stage 3 — Ingestion API

## Purpose

Expose an HTTP entry for edge devices: validate a JPEG, store it in the **raw** object bucket, enqueue asynchronous processing on **Kafka**, return **202 Accepted** immediately with correlation ids. Optional `wait_seconds` / `GET /ingest/result/{request_id}` surface the **per-frame** worker match. The same service also hosts **identity registration** (`/identities*`) for operator clients (not phone UI).

## Gate

| Check | Evidence |
| ----- | -------- |
| HTTP 202 | Body contains `request_id` and `s3_key` |
| Object store | `GET` object from `S3_BUCKET_RAW` succeeds |
| Queue | Consumer sees JSON on `frames.incoming` |

## Architecture

```mermaid
flowchart LR
  edge[Edge] --> api[fr_ingest]
  api --> jpeg[JPEG validator]
  api --> redis[(Redis idempotency)]
  api --> s3[(MinIO raw)]
  api --> kafka[frames.incoming]
```

## Sequence

See [HTTP ingestion API sequence](../reference/http-ingestion-api.md) and diagram below.

```mermaid
sequenceDiagram
  participant Client
  participant API as fr_ingest
  participant Redis
  participant S3
  participant Kafka

  Client->>API: POST /ingest/frame
  API->>API: read_and_validate_jpeg
  opt Idempotency-Key
    API->>Redis: GET cache
    Redis-->>API: prior result → 202 replay
  end
  API->>S3: upload_fileobj
  API->>Kafka: produce FrameIncomingMessage
  API-->>Client: 202 + X-Request-ID
```

## API summary

| Area | Paths |
| ---- | ----- |
| Ingest | `POST /ingest/frame`, `GET /ingest/result/{request_id}`, `GET /healthz` |
| Registration | `POST /identities/register`, `GET/POST/DELETE /identities…` ([how-to](../how-to/register-identities.md)) |

Full spec: [HTTP ingestion API reference](../reference/http-ingestion-api.md)

### Success example

**Request:**

```http
POST /ingest/frame HTTP/1.1
Host: localhost:8000
Content-Type: multipart/form-data; boundary=----boundary
Idempotency-Key: doorbell-front-001
X-Request-ID: optional-client-trace-id

------boundary
Content-Disposition: form-data; name="device_id"

doorbell-01
------boundary
Content-Disposition: form-data; name="camera_name"

front
------boundary
Content-Disposition: form-data; name="timestamp_ms"

1710000000000
------boundary
Content-Disposition: form-data; name="frame"; filename="shot.jpg"
Content-Type: image/jpeg

<binary JPEG bytes>
------boundary--
```

**Response `202`:**

```http
HTTP/1.1 202 Accepted
X-Request-ID: a1b2c3d4e5f64789a0b1c2d3e4f56789
Content-Type: application/json

{"request_id":"a1b2c3d4e5f64789a0b1c2d3e4f56789","s3_key":"raw/doorbell-01/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg"}
```

### Error example (`415`)

```json
{
  "detail": "missing JPEG EOI marker (expected FF D9)"
}
```

## Key modules

| Module | Responsibility |
| ------ | -------------- |
| `app.py` | Routes, orchestration |
| `jpeg.py` | SOI `FF D8`, EOI `FF D9`, `INGEST_MAX_UPLOAD_BYTES` |
| `s3_keys.py` | Deterministic key paths |
| `idempotency.py` | Redis-backed replay |
| `auth.py` | RS256 JWT when `AUTH_MODE=required` |
| `middleware.py` | `X-Request-ID`, JSON access logs |
| `deps.py` | Cached S3/Kafka/Redis clients |

## Kafka message produced

[Kafka frame message](../reference/kafka-frame-message.md) — same `request_id` and `s3_key` as HTTP body.

## Configuration

| Variable | Default | Role |
| -------- | ------- | ---- |
| `AUTH_MODE` | `required` in template; use `disabled` locally | JWT gate |
| `INGEST_MAX_UPLOAD_BYTES` | 5242880 | Max JPEG size |
| `INGEST_IDEMPOTENCY_TTL_SECONDS` | 86400 | Idempotency cache TTL |
| `JWT_PUBLIC_KEY_PEM` | — | Required when auth required |

## Run and verify

```powershell
.\.venv\Scripts\python -m fr_ingest
# Default bind 0.0.0.0:8000 — LAN-reachable; see uvicorn binding in __main__
curl.exe http://localhost:8000/healthz
```

How-to: [Run ingestion API](../how-to/run-ingestion-api.md) · [Register identities](../how-to/register-identities.md)

## Failure modes

| Failure | HTTP | User impact |
| ------- | ---- | ----------- |
| Bad JPEG | 415 | Client must retake/send valid image |
| S3 down | 502 | Frame not stored; client may retry with same Idempotency-Key |
| Kafka down | 502 | Object may exist without consumer job — ops alert |
| Duplicate Idempotency-Key | 202 (cached) | Safe retry |

## Tests

- `tests/unit/test_ingest_endpoint.py` — auth, idempotency, validation (mocks)
- `tests/integration/test_stage3_ingest_e2e.py` — real MinIO + Kafka

## Next

[Stage 4 — Worker fetch](stage-4-worker-fetch.md)
