# Getting started

See [Design overview](design-overview.md) for how this repository fits into the full system and what the implemented stages include.

## Prerequisites

- Python 3.11+
- Git (recommended)
- Docker Desktop (required starting at Stage 1 for local Postgres, Redis, MinIO, and Redpanda/Kafka)

## Repository layout

```text
.
|-- docs/                 # Documentation
|-- infra/                # Docker Compose and local infra (Stage 1+)
|-- alembic/              # Database migrations (Stage 2+)
|-- src/fr_core/          # Shared settings, schemas, and small CLI gates
|-- .env.example          # Template for local secrets (copy to .env)
|-- pyproject.toml        # Python package metadata and dependencies
`-- README.md             # Project overview and quick links
```

## Stage 0 - configuration gate

The codebase validates required environment variables before services rely on them.

1. Create and activate a virtual environment, then install the package in editable mode:

   ```powershell
   cd "C:\Users\sudha\OneDrive\Desktop\Face recognition"
   python -m venv .venv
   .\.venv\Scripts\pip install -e .
   ```

2. Copy the environment template and run the check:

   ```powershell
   copy .env.example .env
   .\.venv\Scripts\python -m fr_core.config_check
   ```

   You should see `config_check: OK` and a JSON summary without passwords or keys.

3. Fail-fast test: temporarily remove `.env` or delete a required variable. Re-run `config_check`; it must exit with code `1` and report validation errors.

## Stage 1 - local infrastructure (Docker)

1. Start Postgres, Redis, MinIO, and Redpanda:

   ```powershell
   docker compose -f infra/docker-compose.yml up -d
   ```

2. Follow [How to run the local stack](how-to/run-local-stack.md) for verification (pgvector, Redis, MinIO buckets, Kafka topic, `config_check`).

## Stage 2 - database migrations

1. Reinstall the package so the new dependencies are available:

   ```powershell
   .\.venv\Scripts\pip install -e .
   ```

2. Apply the initial schema to local Postgres:

   ```powershell
   .\.venv\Scripts\python -m alembic upgrade head
   ```

3. Confirm the migration version and created tables:

   ```powershell
   .\.venv\Scripts\python -m alembic current
   docker compose -f infra/docker-compose.yml exec postgres psql -U app -d app -c "\dt"
   ```

## Next steps

- Read [Configuration reference](configuration.md) to understand each variable.
- Follow [Implementation roadmap](implementation-roadmap.md) for Stage 3 (ingestion API) onward.
