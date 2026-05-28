# Stage 6 — Temporal voting and events

## Purpose

A single frame match is **not** enough to alert the homeowner. Stage 6 requires **consensus** across multiple recent frames (same camera) before inserting an **`events`** row, and applies a **cooldown** so the same person does not generate repeated events every second.

## Gate

| Scenario | Expected |
| -------- | -------- |
| N agreeing votes in window | One `events` row (`recognition_status` matched or unknown) |
| Consensus during cooldown | `vote_result: cooldown` in audit; **no** second event |

Default: `VOTE_MIN_MATCHES=3` within `VOTE_WINDOW_SECONDS=30`.

## Architecture

```mermaid
flowchart TB
  match[Stage 5 match result] --> vote[TemporalVoter.record]
  vote --> redis[(Redis votes)]
  vote --> decision{consensus?}
  decision -->|yes, not cooldown| event[(events table)]
  decision -->|yes, cooldown| suppress[audit cooldown]
  decision -->|no| pending[audit pending]
```

## Sequence (consensus → event)

```mermaid
sequenceDiagram
  participant W as fr_worker
  participant R as Redis
  participant PG as PostgreSQL

  loop Each frame
    W->>R: LPUSH vote JSON
    W->>R: LTRIM window
    W->>W: count votes in time window
  end
  alt count >= VOTE_MIN_MATCHES and not cooldown
    W->>PG: INSERT events
    W->>R: SET cooldown TTL
    W->>R: DEL vote list
    W->>PG: audit commit_match / commit_unknown
  else if consensus but cooldown
    W->>PG: audit cooldown
  else
    W->>PG: audit pending
  end
```

## Vote record (Redis)

[List details](../reference/redis-key-patterns.md)

```json
{
  "identity_id": "550e8400-e29b-41d4-a716-446655440000",
  "request_id": "frame-request-id",
  "ts_ms": 1710000000001,
  "similarity": 0.95
}
```

`identity_id: null` → unknown vote bucket (`__unknown__`).

## Consensus algorithm (summary)

1. Keep votes with `ts_ms >= now - VOTE_WINDOW_SECONDS`.
2. Group by `identity_id` (or unknown).
3. If any group has **≥ `VOTE_MIN_MATCHES`**, pick winner (highest count, then avg similarity).
4. If cooldown key exists for that identity/camera → **COOLDOWN**.
5. Else insert `events`, set cooldown, **clear vote list**.

## `events` row (example)

| Column | Example |
| ------ | ------- |
| `request_id` | Id of **consensus frame** (winning vote's `request_id`) |
| `device_id` | From Kafka message |
| `recognition_status` | `matched` or `unknown` |
| `matched_identity_id` | UUID if matched |
| `confidence` | Similarity as `Numeric(5,4)` |
| `raw_s3_key` | From triggering message |

```sql
SELECT request_id, recognition_status::text, matched_identity_id, confidence
FROM events
WHERE device_id = 'doorbell-01'
ORDER BY created_at DESC
LIMIT 5;
```

## Audit: `stage6.voting`

| `vote_result` | Meaning |
| ------------- | ------- |
| `pending` | Vote stored; not enough agreement yet |
| `commit_match` | Event created for known identity |
| `commit_unknown` | Event created for unknown face |
| `cooldown` | Would have committed but suppressed |

## Configuration

| Variable | Default |
| -------- | ------- |
| `VOTE_WINDOW_SIZE` | 5 |
| `VOTE_WINDOW_SECONDS` | 30 |
| `VOTE_MIN_MATCHES` | 3 |
| `EVENT_COOLDOWN_SECONDS` | 60 |

## Tuning guide

| Goal | Adjust |
| ---- | ------ |
| Fewer false alerts | Raise `VOTE_MIN_MATCHES` or `MATCH_MIN_SIMILARITY` |
| Faster alerts | Lower `VOTE_MIN_MATCHES` (min 2) |
| Less repeat notifications | Raise `EVENT_COOLDOWN_SECONDS` |

How-to: [Temporal voting](../how-to/temporal-voting.md)

## Tests

- `tests/unit/test_voting.py`
- `tests/integration/test_stage6_voting.py`

## Next

[Stage 7 — Notifications](stage-7-notifications.md)
