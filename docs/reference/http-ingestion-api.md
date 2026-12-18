# HTTP ingestion API reference

Service: **`fr_ingest`** (FastAPI). Default base URL: `http://localhost:8000` (binds `0.0.0.0:8000`).

Also reachable over LAN (`http://<host-lan-ip>:8000`) or a Cloudflare quick tunnel (`https://….trycloudflare.com`) — see [Register identities](../how-to/register-identities.md#expose-for-another-device-terminal-testing).

## Endpoints

### Identity registration

Operator APIs to create known people and store a reference face embedding. How-to: [Register identities](../how-to/register-identities.md).

All `/identities*` routes require admin auth when `ADMIN_API_TOKEN` is set:

| Header | Value |
| ------ | ----- |
| `X-Admin-Token` | `ADMIN_API_TOKEN` |
| or `Authorization` | `Bearer <ADMIN_API_TOKEN>` |

If `ADMIN_API_TOKEN` is empty and `AUTH_MODE=disabled`, these routes are open (local only).

| Method | Path | Body | Success |
| ------ | ---- | ---- | ------- |
| `POST` | `/identities/register` | multipart: `display_name`, `frame` (JPEG) | `201` create + enroll |
| `POST` | `/identities` | JSON `{"display_name":"Alice"}` | `201` create only |
| `POST` | `/identities/{id}/enroll` | multipart: `frame` (JPEG) | `200` upsert embedding |
| `GET` | `/identities` | — | `200` list (`?include_inactive=true`) |
| `GET` | `/identities/{id}` | — | `200` one person |
| `DELETE` | `/identities/{id}` | — | `200` deactivate |

**`POST /identities/register` response `201`:**

```json
{
  "ok": true,
  "status": "active",
  "identity_id": "...",
  "display_name": "Alice",
  "model_name": "deterministic-v1",
  "embedding_dim": 512
}
```

| Status | When |
| ------ | ---- |
| `401` | Missing/wrong admin token |
| `415` | Invalid JPEG |
| `422` | Empty name, or no face detected (InsightFace) |
| `404` | Unknown `identity_id` on get/enroll/delete |
| `409` | Enroll conflict (e.g. inactive identity) |

Example:

```powershell
curl.exe -X POST "http://localhost:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@C:\photos\alice.jpg;type=image/jpeg"
```

### `GET` / `POST /tools/register`

Laptop webcam page + same-origin enroll submit. Gated by `TOOLS_REGISTER_ENABLED` (auto-on only when `AUTH_MODE=disabled`). How-to: [Register identities](../how-to/register-identities.md#live-capture-laptop-camera).

### `GET /healthz`

Liveness probe.

**Response `200`:**

```json
{ "status": "ok" }
```

### `GET /ingest/result/{request_id}`

Poll the worker match outcome for a frame that was already accepted. Uses the same JWT gate as `POST /ingest/frame` when `AUTH_MODE=required`.

**Response `200`:**

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "match_status": "matched",
  "matched": true,
  "identity_id": "...",
  "display_name": "Alice",
  "similarity": 0.95,
  "no_face": false,
  "model_name": "deterministic-v1",
  "face_count": 2,
  "faces": [
    {
      "bbox": [10.0, 20.0, 110.0, 140.0],
      "quality": 0.98,
      "matched": true,
      "identity_id": "...",
      "display_name": "Alice",
      "similarity": 0.95
    },
    {
      "bbox": [200.0, 30.0, 280.0, 130.0],
      "quality": 0.81,
      "matched": false
    }
  ]
}
```

`match_status` is one of: `pending`, `matched`, `unknown`, `no_face`, `failed` (the frame could not be processed and was set aside).

Top-level `matched` / `identity_id` / `similarity` describe the **primary** face (largest bbox). `faces` lists every detected face in the frame (Phase 1 multi-face; voting/notify still use primary only unless `visit_id` is set).

### `GET /ingest/visit/{visit_id}`

Poll the **finalized visit** event for a wake burst (`visit_id` from form fields). Same JWT gate as other ingest routes when `AUTH_MODE=required`.

| Query | Required | Description |
| ----- | -------- | ----------- |
| `device_id` | no | Device that sent the visit. Without it, a `visit_id` used by several devices returns `409`. Defaults to the JWT `device_id` claim. |
| `request_id` | no | `request_id` of any frame in the visit. Use it when a device reuses visit ids, to avoid reading an earlier visit. |

A visit is finalized by `visit_end`, by `VISIT_MAX_FRAMES`, or after `VISIT_IDLE_TIMEOUT_SECONDS` without frames. A device that sends the same `visit_id` again later (by frame timestamp) starts a new visit.

**Response when pending:**

```json
{ "visit_id": "550e8400-...", "status": "pending" }
```

**Response when finalized:** includes `summary`, `identities`, `tracks`, `frame_count`, `recognition_status`, and primary `matched_identity_id`.

### `POST /ingest/video`

Upload a short video clip; the server samples JPEGs (see `VIDEO_SAMPLE_FPS` / `VIDEO_MAX_FRAMES`) and ingests them as **one visit** (`visit_end` on the last frame). Requires OpenCV (`pip install -e ".[ml]"`).

| Part | Location | Required | Description |
| ---- | -------- | -------- | ----------- |
| `device_id` | form | yes | Device id |
| `camera_name` | form | yes | Camera label |
| `timestamp_ms` | form | yes | Epoch ms for the first sampled frame |
| `location` | form | no | Optional |
| `visit_id` | form | no | Wake id; server generates one if omitted |
| `wait_seconds` | form | no | `0`–`120`; wait for visit finalize |
| `video` | file | yes | Short clip (mp4/mov/avi/…) |

**Response `202`:** `{ "visit_id", "frame_count", "request_ids", "s3_keys", "status": "accepted" }`. With wait, may include finalized visit fields.

### `POST /ingest/frame`

Accept one JPEG frame, store in MinIO, publish job to Kafka. Matching still runs in `fr_worker`.

**Status:** `202 Accepted` by default. With `wait_seconds` > 0, may return `200` once match audit is ready.

#### Request

| Part | Location | Required | Description |
| ---- | -------- | -------- | ----------- |
| `device_id` | form field | yes | Logical device id (trimmed; non-empty) |
| `camera_name` | form field | yes | Camera label on device |
| `timestamp_ms` | form field | yes | Epoch milliseconds (≥ 0) |
| `location` | form field | no | Optional location string |
| `wait_seconds` | form field | no | `0`–`60`. If > 0, wait for worker match before responding |
| `visit_id` | form field | no | Wake-burst id shared by frames in one doorbell wake |
| `visit_end` | form field | no | `true`/`false` (default false). Finalize visit when true (requires `visit_id`) |
| `frame` | file upload | yes | JPEG file (`image/jpeg`) |
| `Authorization` | header | if `AUTH_MODE=required` | `Bearer <JWT>` (RS256) |
| `Idempotency-Key` | header | no | Safe retry key (scoped per `device_id`) |
| `X-Request-ID` | header | no | Correlation id; server generates UUID hex if omitted |

**Content-Type:** `multipart/form-data`

#### Success response `202` (default, no wait)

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

#### Success response with wait (`wait_seconds=15`)

May be `200` when match finished, or `202` with `match_status: "timeout"`:

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "s3_key": "raw/dev1/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg",
  "match_status": "matched",
  "matched": true,
  "identity_id": "...",
  "display_name": "Alice",
  "similarity": 0.95,
  "no_face": false,
  "model_name": "deterministic-v1",
  "face_count": 1,
  "faces": [
    {
      "bbox": [0.0, 0.0, 1.0, 1.0],
      "quality": 1.0,
      "matched": true,
      "identity_id": "...",
      "display_name": "Alice",
      "similarity": 0.95
    }
  ]
}
```

- `request_id` — server-assigned frame ID used by the audit log, Kafka message, and worker. The `X-Request-ID` header correlates the HTTP attempt.
- `s3_key` — object key in `S3_BUCKET_RAW` (see [S3 key layout](s3-key-layout.md)).
- `matched` / `match_status` — primary-face recognition result from the worker (not the multi-frame voting event).
- `faces` / `face_count` — all faces matched in that JPEG when the worker used multi-face embed.
#### Error responses

| Status | When | Example `detail` |
| ------ | ---- | ---------------- |
| `415` | Invalid JPEG (SOI/EOI, size) | `"missing JPEG EOI marker (expected FF D9)"` |
| `422` | Validation (empty device, bad timestamp) | `"device_id and camera_name are required"` |
| `401` | JWT missing/invalid (`AUTH_MODE=required`) | `"missing bearer token"` |
| `502` | S3 or Kafka failure after validation | `"s3 upload failed: ..."` |
| `409` | Same retry key in progress or reused with different pending upload data | `"Frame upload already in progress"` |
| `503` | Redis unavailable for an upload with an idempotency key | `"Idempotency store unavailable"` |

#### Example: PowerShell

```powershell
curl.exe -X POST "http://localhost:8000/ingest/frame" `
  -H "X-Request-ID: my-trace-001" `
  -H "Idempotency-Key: upload-2024-03-09-001" `
  -F "device_id=doorbell-01" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "location=porch" `
  -F "wait_seconds=15" `
  -F "frame=@C:\photos\visitor.jpg;type=image/jpeg"
```

Poll later if you did not wait:

```powershell
curl.exe "http://localhost:8000/ingest/result/YOUR_REQUEST_ID"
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
