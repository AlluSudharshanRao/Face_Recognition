# Temporal voting and events (Stage 6)

> Stage reference: [stage-6-voting.md](../stages/stage-6-voting.md)

After embedding match (Stage 5), the worker records each frame outcome in **Redis** and commits an **`events`** row only when consensus and cooldown rules pass.

**Visit path:** if the Kafka message has a non-empty `visit_id`, temporal voting is **skipped**. Faces aggregate per device in Redis until `visit_end`, `VISIT_MAX_FRAMES` or `VISIT_IDLE_TIMEOUT_SECONDS`. See [Multi-identity visit and video](multi-identity-video.md).

## How it works

1. Every face in a processed frame adds a vote for a registered person or for a stranger.
2. Frames are kept per `device_id` + `camera_name` in a sliding window (`VOTE_WINDOW_SIZE`, `VOTE_WINDOW_SECONDS`).
3. Anybody seen in at least `VOTE_MIN_MATCHES` of those frames gets an `events` row, unless they are on **cooldown** (`EVENT_COOLDOWN_SECONDS`).
4. Strangers are told apart by comparing their faces (`MATCH_MIN_SIMILARITY`), so a second stranger is reported while the first is on cooldown.
5. Further sightings during cooldown are logged as `vote_result: cooldown` without a new event.

One frame can therefore lead to several events: one for each registered person and one for all new strangers in it (`people_count` says how many).

**When a name is used:** the person matched in `VOTE_MIN_MATCHES` frames, or in more than half of the frames they were seen in. Somebody who matches less often may only look similar, so they are reported as unknown, with the name in `possible_identities`. If the name is confirmed shortly after, a second event reports it.

A name has to fit the face: somebody who matches Alice once, but does not resemble the Alice seen a moment ago, is treated as somebody else.

**Blurry and tiny faces** cannot be told apart. They are ignored while somebody is clearly visible, and for 10 seconds after a reported person was last seen clearly, because that is usually the same person walking away. Otherwise they are reported once per cooldown as an unknown with `unclear: true`.

**Strangers who pass quickly:** if no single stranger is seen often enough, but strangers were seen in `VOTE_MIN_MATCHES` frames together, they are reported together.

Audit stage: `stage6.voting`.

## Configuration

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `VOTE_WINDOW_SIZE` | `5` | Max recent frames remembered per camera |
| `VOTE_WINDOW_SECONDS` | `30` | Only frames this recent count |
| `VOTE_MIN_MATCHES` | `3` | Frames a person must appear in |
| `EVENT_COOLDOWN_SECONDS` | `60` | Suppress duplicate events for the same person and camera |

Redis key: `fr:camera:[device, camera]` ([details](../reference/redis-key-patterns.md#temporal-voting-stage-6)).

## Verify

```powershell
.\.venv\Scripts\python -m pytest tests\unit\test_voting.py -m unit
.\.venv\Scripts\python -m pytest tests\integration\test_stage6_voting.py -m integration
```
