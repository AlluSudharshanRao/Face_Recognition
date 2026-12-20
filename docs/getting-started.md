# Getting started

See [Design overview](design-overview.md) for the full system picture, [Stage reference](stages/README.md) for in-depth per-stage docs (diagrams and examples), and [Full pipeline sequence](reference/full-pipeline-sequence.md) for the end-to-end flow.

## Prerequisites

- Python 3.11+
- Git (recommended)
- Docker Desktop (Stages 1+)
- PowerShell or bash for commands below

## Repository layout

```text
.
|-- src/fr_core/          # Settings, schemas, DB models, embeddings, voting, notifications
|-- src/fr_ingest/        # FastAPI ingestion + identity registration (Stage 3/5)
|-- src/fr_worker/        # Kafka worker (Stages 4-7)
|-- alembic/              # Database migrations (Stage 2+)
|-- infra/                # Docker Compose (Stage 1)
|-- tests/                # unit + integration (pytest markers)
|-- docs/                 # Documentation (you are here)
`-- .env.example          # Copy to .env
```

## 1. Python environment (Stage 0)

```powershell
cd "C:\Users\sudha\OneDrive\Desktop\Face recognition"
python -m venv .venv
.\.venv\Scripts\pip install -c constraints.txt -e ".[test]"
copy .env.example .env
.\.venv\Scripts\python -m fr_core.config_check
```

Expect `config_check: OK` and redacted JSON (no secrets).

Detail: [Stage 0](stages/stage-0-config.md).

## 2. Local stack (Stage 1)

```powershell
docker compose -f infra/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File infra/verify-stage1.ps1
```

Detail: [Run local stack](how-to/run-local-stack.md).

## 3. Database migrations (Stage 2)

```powershell
.\.venv\Scripts\python -m alembic upgrade head
.\.venv\Scripts\python -m alembic current
```

Detail: [Add database migration](how-to/add-database-migration.md).

## 4. Ingestion API (Stage 3)

Terminal A:

```powershell
.\.venv\Scripts\python -m fr_ingest
```

Terminal B — POST a valid JPEG (SOI `FF D8`, EOI `FF D9`):

```powershell
curl.exe -X POST http://localhost:8000/ingest/frame `
  -F "device_id=dev1" -F "camera_name=front" -F "timestamp_ms=1710000000000" `
  -F "frame=@your.jpg;type=image/jpeg"
```

Expect **202** with `request_id` and `s3_key`. Optional: `wait_seconds=15` to block until the worker match result is ready (needs worker running), or poll `GET /ingest/result/{request_id}`.

For **multi-person visits** or a short **video clip**, see [Multi-identity visit and video](how-to/multi-identity-video.md) (`visit_id` / `POST /ingest/video`).

Detail: [Run ingestion API](how-to/run-ingestion-api.md), [HTTP API](reference/http-ingestion-api.md).

## 5. Register a known identity (Stage 5)

**HTTP (preferred for other devices / terminal testing):**

```powershell
curl.exe -X POST "http://127.0.0.1:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@.\your.jpg;type=image/jpeg"
```

Set `ADMIN_API_TOKEN` in `.env` (see `.env.example`). To hit this from another laptop, use LAN IP or Cloudflare Tunnel — [Register identities](how-to/register-identities.md).

**CLI alternative:**

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\your.jpg
```

Detail: [Register identities](how-to/register-identities.md), [Enroll and match](how-to/enroll-and-match.md).

## 6. Worker — full pipeline (Stages 4–7)

```powershell
.\.venv\Scripts\python -m fr_worker
```

For a bounded run (CI-style):

```powershell
$env:WORKER_MAX_MESSAGES = "1"
.\.venv\Scripts\python -m fr_worker
```

The worker runs fetch → multi-face match → temporal voting **or** visit aggregation → notification. Check `audit_log`, `events`, and `notifications` in Postgres.

Detail: [Run worker](how-to/run-worker.md), [Temporal voting](how-to/temporal-voting.md), [Multi-identity visit and video](how-to/multi-identity-video.md), [Notifications](how-to/notifications.md).

## 7. Run tests

```powershell
.\.venv\Scripts\python -m pytest -m unit
.\.venv\Scripts\python -m pytest -m integration
```

Integration tests require Docker stack + `.env` (see CI in `.github/workflows/ci.yml`).

GitHub runs all of them on every push, including those with the real face model; there, a skipped test counts as failed. `.github/workflows/security.yml` looks for known security problems in our packages (also once a week) and in our code.

## Next steps

- [Configuration reference](configuration.md) — all environment variables.
- [Implementation roadmap](implementation-roadmap.md) — Stage 8 and gates.
- [How-to index](how-to/README.md) — operational procedures.
