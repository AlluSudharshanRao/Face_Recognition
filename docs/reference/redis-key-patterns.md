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
| `fr:vote:{device_id}:{camera_name}` | list | ~`2 × VOTE_WINDOW_SECONDS` | JSON vote records (LPUSH, LTRIM) |
| `fr:cooldown:{device_id}:{camera_name}:{identity_key}` | string | `EVENT_COOLDOWN_SECONDS` | `"1"` |

**Vote JSON shape:**

```json
{
  "identity_id": "550e8400-e29b-41d4-a716-446655440000",
  "request_id": "a1b2c3d4...",
  "ts_ms": 1710000000000,
  "similarity": 0.9567
}
```

`identity_id` is `null` in JSON for unknown (non-match) votes. Cooldown `identity_key` uses `__unknown__` for unknown bucket.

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
