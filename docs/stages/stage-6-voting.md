# Stage 6 — Temporal voting and events

## Purpose

A single frame match is **not** enough to alert the homeowner. Stage 6 requires **consensus** across multiple recent frames (same camera) before inserting an **`events`** row, and applies a **cooldown** so the same person does not generate repeated events every second.

## Gate

| Scenario | Expected |
| -------- | -------- |
| Someone seen in N frames of the window | One `events` row for them (`recognition_status` matched or unknown) |
| Another person during that cooldown | Their own `events` row |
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
    W->>R: add faces to camera state (atomic)
    W->>W: count recent frames per person
    alt someone seen in VOTE_MIN_MATCHES frames, not on cooldown
      W->>PG: INSERT events (one per person), notifications, audit commit_*
      W->>R: start their cooldown, drop their used votes
    else seen often enough but on cooldown
      W->>PG: audit cooldown
    else
      W->>PG: audit pending
    end
  end
```

State in Redis: [key and JSON shape](../reference/redis-key-patterns.md#temporal-voting-stage-6).

## Consensus algorithm (summary)

1. Take the last `VOTE_WINDOW_SIZE` frames that are within `VOTE_WINDOW_SECONDS` of this one.
2. Set aside everybody on cooldown. Sort the other faces into **people** by likeness; a matching name only joins faces that also look alike.
3. Somebody seen in **≥ `VOTE_MIN_MATCHES`** frames is reported: `commit_match` if that many frames matched, or more than half of those they were seen in; otherwise `commit_unknown` (with `possible_identities` if some matched).
4. If no stranger was seen often enough, but that many frames show some stranger, report them together.
5. Cooldowns start only after the database commit, so a failed commit loses nothing.

## `events` row (example)

| Column | Example |
| ------ | ------- |
| `request_id` | Id of the person's best frame. If that frame shows several faces, `:{identity_id}` or `:unknown` is appended (a hash if that exceeds 100 characters) |
| `device_id` | From Kafka message |
| `recognition_status` | `matched` or `unknown` |
| `matched_identity_id` | UUID if matched |
| `confidence` | Similarity as `Numeric(5,4)` |
| `raw_s3_key` | From the same frame |
| `metadata_json` | `vote_count`, `people_count` (strangers reported together), `unclear` (nobody could be seen clearly), `possible_identities` (names that matched too rarely) |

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

## Things and animals

In a visit, every kind of thing seen is collected across its photos and saved with the visit's event (`things` and `thing_sightings`). From a camera without visits, a kind must be seen in `OBJECT_MIN_FRAMES` photos within `VOTE_WINDOW_SECONDS`; it is then reported once, as an `object_detection` event (audit stage `stage6.things`), and not again until it was gone for `OBJECT_QUIET_SECONDS`. See [Things and animals](../how-to/things-and-animals.md).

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
