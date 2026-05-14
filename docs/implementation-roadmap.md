# Implementation roadmap (local-first)

This roadmap matches the staged plan used for development: each stage ends with verifiable outcomes before the next begins. Original phase/task detail lives in [`references/face_recognition_phased_plan.docx`](references/face_recognition_phased_plan.docx).

## Principles

- Same contracts in local and cloud: topic names, S3 key layout, DB migrations, and Redis key patterns should not change when you deploy; only endpoints and credentials change.
- Config-driven: all external systems are reached via environment variables validated by `fr_core` (see [Configuration](configuration.md)).

## Stage summary

| Stage | Focus | Gate (must pass before next stage) |
| ----- | ----- | ----------------------------------- |
| **0** | Repo skeleton, `fr_core` settings/schemas, `python -m fr_core.config_check` | Config loads; missing env fails fast; summary is redacted |
| **1** | Docker Compose: Postgres + pgvector, Redis, MinIO, Redpanda/Kafka | Health checks: DB extension, Redis PING, S3 put/get, topic produce/consume |
| **2** | Alembic (or equivalent) migrations for `events`, `identities`, `notifications`, `audit_log`, `feedback` | Clean migration from empty DB; tables present |
| **3** | FastAPI ingestion: `POST /ingest/frame` -> MinIO + Kafka | 202 + `request_id`; object exists; message on `frames.incoming` |
| **4** | ML worker: consume -> detect -> quality -> `audit_log` | Known/blank/blurry image behaviors; idempotency documented |
| **5** | Embeddings + pgvector search | Enroll + match known; reject unknown |
| **6** | Temporal voting + event state in Redis + `events` rows | Consensus + cooldown behavior |
| **7** | Notification stub + `notifications` persistence | One notification per committed event |
| **8** | E2E script + failure drills | Happy path + degraded dependency behavior |

## Current status

- **Stage 0** - implemented: shared package, `.env.example`, config gate.
- **Stage 1** - implemented: `infra/docker-compose.yml` (Postgres+pgvector, Redis, MinIO, Redpanda), init SQL + bucket/topic bootstrap, [how-to: run local stack](how-to/run-local-stack.md).
- **Stage 2** - implemented: Alembic configuration, shared SQLAlchemy metadata/models, initial schema migration for `events`, `identities`, `notifications`, `audit_log`, and `feedback`.

## Verification commands

Use the copy-paste commands in:

- [Run local stack](how-to/run-local-stack.md)
- [Add database migration](how-to/add-database-migration.md)
