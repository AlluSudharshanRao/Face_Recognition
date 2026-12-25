# Face recognition pipeline

Local-first implementation of a face-recognition notification pipeline (ingestion → queue → ML → storage/state → notifications), aligned with the architecture specs in `docs/references/`.

## Documentation

Canonical docs: [`docs/README.md`](docs/README.md).

| Audience | Start here |
| -------- | ---------- |
| New to the repo | [Design overview](docs/design-overview.md) |
| Per-stage deep dive (diagrams, API examples) | [Stage reference](docs/stages/README.md) (Stages 0–8) |
| HTTP / Kafka / Redis contracts | [Technical reference](docs/reference/README.md) |
| End-to-end sequence | [Full pipeline](docs/reference/full-pipeline-sequence.md) |
| Hands-on tutorial | [Getting started](docs/getting-started.md) |
| Multi-person visit / video | [Multi-identity visit and video](docs/how-to/multi-identity-video.md) |
| Animals, vehicles and things besides faces | [Things and animals](docs/how-to/things-and-animals.md) |
| Env vars and wire formats | [Configuration](docs/configuration.md) |
| Trying it out in a browser | [Use the dashboard](docs/how-to/use-the-dashboard.md) at `/dashboard` |
| Running it for real | [Run in production](docs/how-to/run-in-production.md) |
| Operations | [How-to index](docs/how-to/README.md) |

Also: [Glossary](docs/glossary.md) · [Architecture](docs/architecture.md) · [Roadmap](docs/implementation-roadmap.md) · [Problems & solutions](docs/problems-and-solutions.md) · [Changelog](CHANGELOG.md)

## Quick start (full local path)

```powershell
cd "C:\Users\sudha\OneDrive\Desktop\Face recognition"
python -m venv .venv
.\.venv\Scripts\pip install -c constraints.txt -e ".[test]"
copy .env.example .env

# Stage 0
.\.venv\Scripts\python -m fr_core.config_check

# Stage 1
docker compose -f infra/docker-compose.yml up -d

# Stage 2
.\.venv\Scripts\python -m alembic upgrade head

# Stage 3 — terminal A
.\.venv\Scripts\python -m fr_ingest

# Stage 5 — register a face (HTTP; or use python -m fr_core.enroll)
# curl.exe -X POST http://127.0.0.1:8000/identities/register -H "X-Admin-Token: dev-admin-token" -F "display_name=Alice" -F "frame=@.\sample.jpg;type=image/jpeg"

# Stages 4–7 — terminal B (after POSTing a frame to :8000)
.\.venv\Scripts\python -m fr_worker

# Stage 8 — full E2E + failure drills (stack must be up)
.\.venv\Scripts\python -m fr_e2e all
```

See [Getting started](docs/getting-started.md) for curl examples and verification steps.

## Repository structure

| Path | Purpose |
| ---- | ------- |
| `src/fr_core/` | Settings, schemas, DB models, embeddings, voting, notifications, `config_check`, `enroll` |
| `src/fr_ingest/` | FastAPI — frame/video ingest, visit poll, `/identities*` registration |
| `src/fr_worker/` | Kafka worker — fetch, multi-face match, vote or visit aggregate, notify |
| `src/fr_core/visit/` | Visit Redis aggregate + within-visit tracks |
| `src/fr_core/detection/` | Animals, vehicles and other things (YOLOX-s): the 80 kinds, their 12 categories and names |
| `src/fr_ops/` | Setup, camera tokens, backups and restoring (`python -m fr_ops`) |
| `alembic/` | Database migrations |
| `constraints.txt` | The exact package versions the project is tested with |
| `infra/` | [docker-compose.yml](infra/docker-compose.yml) — Postgres+pgvector, Redis, MinIO, Redpanda for local use; [production/](infra/production/docker-compose.yml) for real use |
| `src/fr_e2e/` | Stage 8 E2E CLI (`python -m fr_e2e`) |
| `tests/` | `pytest -m unit` / `-m integration` / `-m production` |
| `docs/` | Documentation and reference PDFs/DOCX |

## Implemented stages

| Stage | Status |
| ----- | ------ |
| 0 – Config & contracts | Done |
| 1 – Local stack | Done |
| 2 – Database | Done |
| 3 – Ingestion API | Done |
| 4 – Worker fetch | Done |
| 5 – Embeddings / pgvector | Done |
| 6 – Temporal voting / events | Done |
| 7 – Notifications (log stub) | Done |
| 8 – E2E & failure drills | Done |
| Multi-identity visit / video (Phases 1–4 start) | Done — see [how-to](docs/how-to/multi-identity-video.md) |
| Things and animals (80 kinds), with alert rules per kind | Done — see [how-to](docs/how-to/things-and-animals.md) |

## License

MIT — see [LICENSE](LICENSE).

## Security

See [SECURITY.md](SECURITY.md) for responsible disclosure.
