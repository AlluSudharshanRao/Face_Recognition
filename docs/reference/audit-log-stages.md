# Audit log stages

Table: `audit_log`. Each worker pass on a `request_id` may append multiple rows (one per pipeline stage).

## Columns (conceptual)

| Column | Purpose |
| ------ | ------- |
| `request_id` | Correlates to ingestion 202 / Kafka message |
| `stage` | Pipeline step identifier |
| `status` | `started`, `succeeded`, `failed`, `skipped` |
| `message` | Human-readable summary |
| `detail_json` | Structured metadata (JSONB) |
| `event_id` | Optional FK when linked to `events` |

## Worker stages

### `stage4.worker` — Object fetch

| status | Meaning |
| ------ | ------- |
| `started` | Fetch begun |
| `succeeded` | Bytes read from MinIO; `detail_json.bytes` set |
| `failed` | S3 error |
| `skipped` | N/A (fetch uses replay path without duplicate started) |

**Example `detail_json` (success):**

```json
{ "s3_key": "raw/dev1/front/2024/03/09/abc.jpg", "bytes": 8432 }
```

### `stage5.match` — Embedding search

**Example (matched):**

```json
{
  "s3_key": "raw/...",
  "device_id": "dev1",
  "matched": true,
  "identity_id": "550e8400-e29b-41d4-a716-446655440000",
  "display_name": "Alice",
  "similarity": 0.9567,
  "model_name": "deterministic-v1",
  "face_count": 2,
  "unknown_count": 1,
  "unclear_count": 0,
  "faces": [
    { "bbox": [200, 30, 280, 130], "quality": 0.9, "clear": true, "matched": false },
    { "bbox": [10, 20, 60, 80], "quality": 0.9, "clear": true, "matched": true, "identity_id": "550e8400-...", "display_name": "Alice", "similarity": 0.9567 }
  ]
}
```

The top-level person is the largest **recognised** face.

**Example (unknown):**

```json
{
  "s3_key": "raw/...",
  "matched": false,
  "model_name": "deterministic-v1",
  "min_similarity": 0.92
}
```

### `stage6.voting` — Temporal consensus

**Example (consensus matched):**

```json
{
  "s3_key": "raw/...",
  "vote_result": "commit_match",
  "vote_count": 3,
  "event_id": "...",
  "identity_id": "...",
  "event_created": true,
  "events": [
    { "event_id": "...", "event_created": true, "vote_result": "commit_match", "vote_count": 3, "identity_id": "..." },
    { "event_id": "...", "event_created": true, "vote_result": "commit_unknown", "vote_count": 3, "identity_id": null }
  ]
}
```

`events` has one entry per event this frame led to; the first is repeated at the top level.

`vote_result` values (per-frame path): `pending`, `commit_match`, `commit_unknown`, `cooldown`, `no_face`.

### `stage6.things` — Things reported from a photo without a visit

Written only when the photo led to a report of things or animals (see [Things and animals](../how-to/things-and-animals.md)). The `stage5.match` row of every photo lists what was found in it, as `things`.

```json
{ "event_id": "...", "event_created": true, "kinds": ["dog", "car"] }
```

When `visit_id` is set, the same audit stage records visit aggregation instead of temporal votes:

| `vote_result` | Meaning |
| ------------- | ------- |
| `visit_deferred` | Frame recorded; notify deferred |
| `visit_finalized` | Visit closed; one event + notify |
| `visit_already_finalized` | Late frame after finalize |

A visit closed because its device went quiet has its `visit_finalized` row under the event's `request_id` (`visit:...`), not under a frame.

### `stage7.notify` — Notification

**Example (dispatched):**

```json
{
  "event_id": "...",
  "notification_id": "...",
  "channel": "log"
}
```

### `worker.failed` — Frame set aside

Written with status `failed` when a frame can never be processed. The Kafka message is copied to `KAFKA_TOPIC_FRAMES_FAILED` and the worker moves on. `detail_json.error` holds the reason, `detail_json.device_id` the device. Outages are retried instead and do not write this row.

## Idempotency rule

If a frame already has a successful voting audit entry, the worker skips fetching and matching it again. For a committed event, it retries any outstanding Redis cooldown and window update before committing the Kafka offset.

Query pattern:

```sql
SELECT stage, status, message, detail_json
FROM audit_log
WHERE request_id = 'YOUR_REQUEST_ID'
ORDER BY id ASC;
```
