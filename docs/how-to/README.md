# How-to guides

Task-oriented documentation: short procedures that answer "How do I …?" for operators and developers.

**Conceptual detail per stage:** [Stage reference](../stages/README.md).

| Guide | Stage(s) | Description |
| ----- | -------- | ----------- |
| [Run local stack](run-local-stack.md) | 1 | Start and verify Docker Compose |
| [Add database migration](add-database-migration.md) | 2 | Apply or create Alembic revisions |
| [Run ingestion API](run-ingestion-api.md) | 3 | Start FastAPI ingestion service |
| [Run worker](run-worker.md) | 4–7 | Kafka worker (full pipeline) |
| [Enroll and match](enroll-and-match.md) | 5 | Enroll identities; pgvector matching |
| [Register identities (HTTP)](register-identities.md) | 5+ | Create/enroll people via API; LAN / Cloudflare Tunnel for other devices |
| [Multi-identity visit and video](multi-identity-video.md) | 5–7 | Visit bursts, tracks, `POST /ingest/video`, one visit notify |
| [Temporal voting](temporal-voting.md) | 6 | Redis voting, cooldown, `events` (skipped when `visit_id` set) |
| [Notifications](notifications.md) | 7 | Log stub; `notifications` rows |
| [Run E2E and failure drills](run-e2e.md) | 8 | `python -m fr_e2e` happy path + dependency drills |
| [Things and animals](things-and-animals.md) | 5–7 | Animals, vehicles, things people carry and people whose face is not seen, beside the faces |
| [Use the dashboard](use-the-dashboard.md) | — | Try photos and videos, register and remove people, read the history in a browser |
| [Run in production](run-in-production.md) | — | Own passwords, HTTPS, restarts, backups and restoring, alerts |
| [Observability (MLflow, Prometheus, Grafana)](observability.md) | — | Experiment tracking and monitoring |

Stage 0 (config gate) is covered in [Getting started](../getting-started.md#1-python-environment-stage-0).

Documentation style (Diataxis, changelog expectations): [docs/README.md](../README.md#conventions).
