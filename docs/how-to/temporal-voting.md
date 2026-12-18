# Temporal voting and events (Stage 6)

> Stage reference: [stage-6-voting.md](../stages/stage-6-voting.md)

After embedding match (Stage 5), the worker records each frame outcome in **Redis** and commits an **`events`** row only when consensus and cooldown rules pass.

**Visit path:** if the Kafka message has a non-empty `visit_id`, temporal voting is **skipped**. Faces aggregate per device in Redis until `visit_end`, `VISIT_MAX_FRAMES` or `VISIT_IDLE_TIMEOUT_SECONDS`. See [Multi-identity visit and video](multi-identity-video.md).

## How it works

1. Each processed frame adds a vote: matched `identity_id` or unknown (`null`).
2. Votes are kept per `device_id` + `camera_name` in a sliding window (`VOTE_WINDOW_SIZE`, `VOTE_WINDOW_SECONDS`).
3. When at least `VOTE_MIN_MATCHES` votes agree on the same identity (or unknown), consensus is reached.
4. If that identity is not on **cooldown**, an `events` row is inserted and cooldown is set for `EVENT_COOLDOWN_SECONDS`.
5. Further consensus during cooldown is logged as `vote_result: cooldown` without a new event.

Audit stage: `stage6.voting`.

## Configuration

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `VOTE_WINDOW_SIZE` | `5` | Max recent votes stored per camera |
| `VOTE_WINDOW_SECONDS` | `30` | Only votes this recent count toward consensus |
| `VOTE_MIN_MATCHES` | `3` | Matching votes required to commit |
| `EVENT_COOLDOWN_SECONDS` | `60` | Suppress duplicate events for the same identity/camera |

Redis keys: `fr:vote:{device}:{camera}`, `fr:cooldown:{device}:{camera}:{identity}`.

## Verify

```powershell
.\.venv\Scripts\python -m pytest tests\unit\test_voting.py -m unit
.\.venv\Scripts\python -m pytest tests\integration\test_stage6_voting.py -m integration
```
