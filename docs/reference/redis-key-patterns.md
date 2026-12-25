# Redis key patterns

Redis is used for **ephemeral** state only; Postgres remains the system of record.

## Ingestion idempotency (Stage 3)

| Key | Type | TTL | Value |
| --- | ---- | --- | ----- |
| `ingest:idemp:{device_id}:{idempotency_key}` | string | `INGEST_IDEMPOTENCY_TTL_SECONDS` | JSON `{"request_id","s3_key"}` |

Scoped per **device** so two devices can reuse the same idempotency key safely.

## Temporal voting (Stage 6)

| Key | Type | TTL | Value |
| --- | ---- | --- | ----- |
| `fr:camera:["{device_id}", "{camera_name}"]` | string | 24 hours after the last frame (longer if a window or cooldown is) | JSON state of one camera |
| `fr:things:["{device_id}", "{camera_name}"]` | string | twice `OBJECT_QUIET_SECONDS` (or `VOTE_WINDOW_SECONDS`, if longer) after the last photo with things | Things one camera without visits saw lately, and when each kind it reported was last seen |

**State JSON shape** (embeddings shortened):

```json
{
  "version": 1,
  "frames": [
    {
      "request_id": "a1b2c3d4...",
      "ts_ms": 1710000000000,
      "source": { "request_id": "a1b2c3d4...", "device_id": "doorbell-01" },
      "face_count": 2,
      "faces": [
        { "id": "...", "identity_id": "550e8400-...", "display_name": "Alice", "similarity": 0.95, "embedding": [0.01], "clear": true, "used": false },
        { "id": "...", "identity_id": null, "display_name": null, "similarity": null, "embedding": [0.02], "clear": true, "used": true }
      ]
    }
  ],
  "reported": [
    { "identity_id": null, "embeddings": [[0.02]], "unclear": false, "last_ts_ms": 1710000000000, "until": 1710000060.0 }
  ],
  "pending": null
}
```

- `frames` holds the last `VOTE_WINDOW_SIZE` frames, newest first. `identity_id` is `null` for an unrecognised face. `used` faces already led to a report and cannot lead to another.
- `reported` lists who is on cooldown. Strangers are recognised by `embeddings`, which follow the person while the cooldown lasts.
- `pending` holds people whose event is being saved. Their cooldown starts once the database commit succeeds.
- Votes are compared by frame time, so the long expiry does not make old votes count. It lets a report survive an outage.
- State with another `version` is dropped, so an upgrade forgets recent votes and cooldowns once.
- The document is changed in a `WATCH` transaction, so two workers cannot overwrite each other.

**Privacy:** this key holds face embeddings of unregistered visitors until it expires, a day after the last frame. Open visits (below) hold them too.

The keys `fr:vote:*` and `fr:cooldown:*` of earlier versions are no longer read and expire on their own.

## Visit aggregation (Phase 2)

| Key | Type | TTL | Value |
| --- | ---- | --- | ----- |
| `fr:visit:["{device_id}", "{visit_id}"]` | string | 7 days while open, `VISIT_REDIS_TTL_SECONDS` once finalized | JSON visit aggregate (identities, frame_count, finalized, …) |
| `fr:visits:open` | sorted set | none | Keys of open visits, scored by the time of their last frame |

Visits are scoped per **device**. The worker closes an open visit after `VISIT_IDLE_TIMEOUT_SECONDS` without frames; expiry never closes one.

Used when `visit_id` is present on ingest. Per-frame temporal voting keys are **not** written for visit frames.

## Operational notes

- Keys are **not** namespaced by environment; use separate Redis DB index or instance per env.
- `FLUSHDB` wipes voting and idempotency state (dev only).
