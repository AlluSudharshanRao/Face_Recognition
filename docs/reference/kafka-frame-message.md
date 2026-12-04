# Kafka message: `FrameIncomingMessage`

After ingestion stores a frame, it publishes **one JSON object per upload** to topic `KAFKA_TOPIC_FRAMES_INCOMING` (default `frames.incoming`).

- **Producer:** `fr_ingest`
- **Consumer:** `fr_worker`
- **Message key:** `device_id` (UTF-8 bytes) — partitions work per device
- **Value:** UTF-8 JSON matching `src/fr_core/schemas.py`

## Schema

| Field | Type | Required | Description |
| ----- | ---- | -------- | ----------- |
| `request_id` | string | yes | Same as HTTP 202 body |
| `device_id` | string | yes | Device identifier |
| `camera_name` | string | yes | Camera on device |
| `timestamp_ms` | integer | yes | Epoch ms from upload form |
| `s3_key` | string | yes | Key in raw bucket (no inline image bytes) |
| `location` | string \| null | no | From form field |
| `quality_hints` | object \| null | no | Reserved for cheap ingestion hints |
| `visit_id` | string \| null | no | Wake-burst id; when set, worker aggregates faces and skips per-frame voting |
| `visit_end` | boolean | no | Default `false`. With `visit_id`, finalize visit (one event + one notify) |

## Example message

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "device_id": "doorbell-01",
  "camera_name": "front",
  "timestamp_ms": 1710000000000,
  "s3_key": "raw/doorbell-01/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg",
  "location": "porch",
  "quality_hints": null,
  "visit_id": "550e8400-e29b-41d4-a716-446655440000",
  "visit_end": false
}
```

## Consumer behavior (`fr_worker`)

- Malformed JSON or schema violations: message **committed and skipped** (logged as warning).
- Valid messages: `process_incoming()` runs stages 4–7 (or visit aggregation when `visit_id` is set).
- Consumer group: `WORKER_GROUP_ID` or `fr-worker`; offset policy `WORKER_AUTO_OFFSET_RESET`.

```mermaid
sequenceDiagram
  participant Ingest as fr_ingest
  participant Topic as frames.incoming
  participant Worker as fr_worker

  Ingest->>Topic: produce(key=device_id, value=JSON)
  Worker->>Topic: poll()
  Topic-->>Worker: FrameIncomingMessage
  Worker->>Worker: process_incoming()
  Worker->>Topic: commit offset
```
