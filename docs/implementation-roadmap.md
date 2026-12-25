# Implementation roadmap (local-first)

This roadmap matches the staged plan used for development: each stage ends with verifiable outcomes before the next begins. Original phase/task detail lives in [`references/face_recognition_phased_plan.docx`](references/face_recognition_phased_plan.docx).

**Per-stage documentation:** [Stage reference](stages/README.md) (goal, gate, code, tests for each stage).

## Principles

- Same contracts in local and cloud: topic names, S3 key layout, DB migrations, and Redis key patterns should not change when you deploy; only endpoints and credentials change.
- Config-driven: all external systems are reached via environment variables validated by `fr_core` (see [Configuration](configuration.md)).

## Stage summary

| Stage | Focus | Gate (must pass before next stage) |
| ----- | ----- | ----------------------------------- |
| **0** | Repo skeleton, `fr_core` settings/schemas, `python -m fr_core.config_check` | Config loads; missing env fails fast; summary is redacted |
| **1** | Docker Compose: Postgres + pgvector, Redis, MinIO, Redpanda/Kafka | Health checks: DB extension, Redis PING, S3 put/get, topic produce/consume |
| **2** | Alembic migrations for core tables | Clean migration from empty DB; tables present |
| **3** | FastAPI ingestion: `POST /ingest/frame` → MinIO + Kafka; match wait/poll; `/identities*` on same service | 202 + `request_id`; object exists; message on `frames.incoming` |
| **4** | ML worker: consume → fetch → `audit_log` | Fetch path; idempotency on `request_id` + stage |
| **5** | Embeddings + pgvector search; HTTP register + CLI enroll | Enroll + match known; reject unknown |
| **6** | Temporal voting + event state in Redis + `events` rows | Consensus + cooldown behavior |
| **7** | Notification stub + `notifications` persistence | One notification per committed event |
| **8** | E2E script + failure drills | Happy path + degraded dependency behavior |

## Current status

| Stage | Status | Documentation |
| ----- | ------ | ------------- |
| **0** | Implemented | [stage-0](stages/stage-0-config.md) |
| **1** | Implemented | [stage-1](stages/stage-1-local-stack.md), [run local stack](how-to/run-local-stack.md) |
| **2** | Implemented | [stage-2](stages/stage-2-database.md), [migrations](how-to/add-database-migration.md) |
| **3** | Implemented | [stage-3](stages/stage-3-ingestion.md), [run ingestion API](how-to/run-ingestion-api.md) |
| **4** | Implemented | [stage-4](stages/stage-4-worker-fetch.md), [run worker](how-to/run-worker.md) |
| **5** | Implemented | [stage-5](stages/stage-5-embeddings.md), [register identities](how-to/register-identities.md), [enroll and match](how-to/enroll-and-match.md) |
| **6** | Implemented | [stage-6](stages/stage-6-voting.md), [temporal voting](how-to/temporal-voting.md) |
| **7** | Implemented | [stage-7](stages/stage-7-notifications.md), [notifications](how-to/notifications.md) |
| **8** | Implemented | [stage-8](stages/stage-8-e2e.md), [run E2E](how-to/run-e2e.md) |

## Verification commands

| Scope | Command |
| ----- | ------- |
| Stage 0 | `python -m fr_core.config_check` |
| Stage 1 | `powershell -File infra/verify-stage1.ps1` |
| Stage 2 | `python -m alembic upgrade head` |
| Stages 3–8 | `python -m pytest -m integration` (Docker stack up, `.env` present) |
| Stage 8 E2E CLI | `python -m fr_e2e all` |
| Unit tests | `python -m pytest -m unit` |

Copy-paste procedures: [Getting started](getting-started.md), [How-to index](how-to/README.md).

---

## Planned (not started): feedback and retraining

Stages 0–8 do **not** include human feedback APIs, automatic re-embedding, or model retraining. The `feedback` table exists in Postgres (Stage 2 schema only).

| Planned focus | Detail |
| ------------- | ------ |
| Feedback API + persistence | Submit confirm/reject/label/ignore on events |
| Feedback processor | Re-embed, threshold tuning from feedback |
| Training export + retrain | ONNX/production model lifecycle |

Full specification: **[Feedback and retraining (planned)](future/feedback-and-retraining.md)**.

## Multi-identity doorbell video

| Phase | Status |
| ----- | ------ |
| 1 Multi-face stills | Done — `embed_all` + `faces` on result |
| 2 Visit / session IDs | Done — `visit_id` / `visit_end`, one visit event + notify |
| 3 Tracking across frames | Done — visit tracks (IoU + embedding) |
| 4 Clip upload | Done — `POST /ingest/video`; GPU/real push still open |

Full specification: **[Multi-identity video](future/multi-identity-video.md)**.

### Next to do: times on screen

| To do | Detail |
| ----- | ------ |
| Check a correction made from Search by photo | Fixed by reading the code, not yet tried in the browser: the test visits have no known person to correct. With a visit that names a known person, search by a photo of them, open the visit from the result, mark *Not …*, close it: the result must still show the times and faces of the face searched for, and its frames must say *frame n of N*. |
| Visits open while upgrading to the times | A visit still in progress when the worker first runs with the times kept (migration 20261224_0013) has no sightings for its earlier frames, so its times count from its first frame after the restart. One-off. Better: mark such a visit's times as partial (for example `times_from_frame` in the event) and say so on the page, instead of showing times that start late. |

## Animals and things

| Step | Status |
| ---- | ------ |
| 1 Find them on every photo: YOLOX-s, 80 kinds in 12 categories, the seen-twice rule for cameras without visits, `no_face` visits | Done |
| 2 Rules per category and per kind: pop-up, sound, send, or ignore | Done |
| 3 On the dashboard: boxes, times on screen, Activity's tags and filter, the spreadsheet column | Done |
| 4 Tests and a check in the browser | Done |

Full description: **[Things and animals](how-to/things-and-animals.md)**.

### Next to do: animals and things

| To do | Detail |
| ----- | ------ |
| Parcels and delivery boxes | YOLOX-s does not know them. Needs a second model that finds things named in words (such as OWLv2), run on the photos of a visit, not on every photo |
| Movement with nothing recognised | A visit whose camera saw nothing the models know already says *Nothing recognised*. Telling what moved (a chair, a gate) needs comparing frames, best within restricted areas |
| Restricted areas | Areas drawn on each camera's picture, with alerts only for what is inside them. Parcels and movement need them too |
| Telling pets apart | Like faces: a fingerprint of each animal (such as DINOv2), registered like a person. Works for pets that look different, poorly for look-alikes |
| Every box of a kind in a video frame | A frame of a video shows the surest of each kind only (*Dog ×2*, one box) |
| Real sending | Alerts still go to the server's log only: no SMS, email or app message |

## Liveness detection (planned)

A photo of a registered person is recognised as that person, so a match must not unlock anything. Detecting this needs an extra model, which has not been downloaded.

Full specification: **[Liveness detection](future/liveness-detection.md)**.
