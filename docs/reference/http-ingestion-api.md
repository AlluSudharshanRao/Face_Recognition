# HTTP ingestion API reference

Service: **`fr_ingest`** (FastAPI). Default base URL: `http://localhost:8000`.

## Endpoints

### `GET /healthz`

Liveness probe.

**Response `200`:**

```json
{ "status": "ok" }
```

### `POST /ingest/frame`

Accept one JPEG frame, store in MinIO, publish job to Kafka.

**Status:** `202 Accepted` on success (not `200`).

#### Request

| Part | Location | Required | Description |
| ---- | -------- | -------- | ----------- |
| `device_id` | form field | yes | Logical device id (trimmed; non-empty) |
| `camera_name` | form field | yes | Camera label on device |
| `timestamp_ms` | form field | yes | Epoch milliseconds (≥ 0) |
| `location` | form field | no | Optional location string |
| `frame` | file upload | yes | JPEG file (`image/jpeg`) |
| `Authorization` | header | if `AUTH_MODE=required` | `Bearer <JWT>` (RS256) |
| `Idempotency-Key` | header | no | Safe retry key (scoped per `device_id`) |
| `X-Request-ID` | header | no | Correlation id; server generates UUID hex if omitted |

**Content-Type:** `multipart/form-data`

#### Success response `202`

Headers:

```http
X-Request-ID: a1b2c3d4e5f64789...
Content-Type: application/json
```

Body:

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "s3_key": "raw/dev1/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg"
}
```

- `request_id` — used in `audit_log`, Kafka message, and worker idempotency.
- `s3_key` — object key in `S3_BUCKET_RAW` (see [S3 key layout](s3-key-layout.md)).

#### Error responses

| Status | When | Example `detail` |
| ------ | ---- | ---------------- |
| `415` | Invalid JPEG (SOI/EOI, size) | `"missing JPEG EOI marker (expected FF D9)"` |
| `422` | Validation (empty device, bad timestamp) | `"device_id and camera_name are required"` |
| `401` | JWT missing/invalid (`AUTH_MODE=required`) | `"missing bearer token"` |
| `502` | S3 or Kafka failure after validation | `"s3 upload failed: ..."` |

#### Example: PowerShell

```powershell
curl.exe -X POST "http://localhost:8000/ingest/frame" `
  -H "X-Request-ID: my-trace-001" `
  -H "Idempotency-Key: upload-2024-03-09-001" `
  -F "device_id=doorbell-01" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "location=porch" `
  -F "frame=@C:\photos\visitor.jpg;type=image/jpeg"
```

#### Example: Python `httpx`

```python
import httpx

with open("visitor.jpg", "rb") as f:
    r = httpx.post(
        "http://localhost:8000/ingest/frame",
        data={
            "device_id": "doorbell-01",
            "camera_name": "front",
            "timestamp_ms": 1710000000000,
            "location": "porch",
        },
        files={"frame": ("visitor.jpg", f, "image/jpeg")},
        headers={"Idempotency-Key": "upload-2024-03-09-001"},
    )
assert r.status_code == 202
body = r.json()
print(body["request_id"], body["s3_key"])
```

#### Idempotent replay

If `Idempotency-Key` was used on a prior successful upload for the same `device_id`, the service returns **the same** `202` body from Redis without re-uploading (TTL: `INGEST_IDEMPOTENCY_TTL_SECONDS`).

Redis key: `ingest:idemp:{device_id}:{idempotency_key}`.

## Sequence (ingestion only)

```mermaid
sequenceDiagram
  participant Edge as Edge_device
  participant API as fr_ingest
  participant Redis as Redis
  participant S3 as MinIO
  participant Kafka as Redpanda

  Edge->>API: POST /ingest/frame (multipart)
  API->>API: Validate JPEG, assign request_id
  opt Idempotency-Key
    API->>Redis: GET idempotency cache
    Redis-->>API: hit → 202 replay
  end
  API->>S3: put_object (raw bucket)
  API->>Kafka: produce FrameIncomingMessage
  API-->>Edge: 202 { request_id, s3_key }
```
