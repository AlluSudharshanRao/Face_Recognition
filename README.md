# Face recognition pipeline

Local-first implementation of a face-recognition notification pipeline (ingestion -> queue -> ML -> storage/state -> notifications), aligned with the architecture specs in `docs/references/`.

## Documentation

Canonical docs live under [`docs/`](docs/README.md) (Diataxis-style index: tutorials, reference, explanation).

New to the project? Read [Design overview - onboarding](docs/design-overview.md) first.

- [Getting started](docs/getting-started.md) - Python environment, Stage 0 config gate, and Stage 2 migrations
- [Configuration](docs/configuration.md) - environment variables, Kafka message fields, and migration commands
- [Glossary](docs/glossary.md) - domain terms
- [Architecture](docs/architecture.md) - system context and links to full specs
- [Implementation roadmap](docs/implementation-roadmap.md) - staged delivery and gates
- [Changelog](CHANGELOG.md) - notable changes
- [Reference PDFs / DOCX](docs/references/README.md) - original design documents

## Quick start (Stage 0)

```powershell
cd "C:\Users\sudha\OneDrive\Desktop\Face recognition"
python -m venv .venv
.\.venv\Scripts\pip install -e .
copy .env.example .env
.\.venv\Scripts\python -m fr_core.config_check
```

Expect `config_check: OK` and a JSON summary without secrets.

## Local stack (Stage 1)

With Docker running:

```powershell
docker compose -f infra/docker-compose.yml up -d
```

Details and verification: [docs/how-to/run-local-stack.md](docs/how-to/run-local-stack.md).

## Database migrations (Stage 2)

With the local stack running:

```powershell
.\.venv\Scripts\python -m alembic upgrade head
```

This creates the initial tables for identities, events, notifications, audit logs, and feedback. Workflow details: [docs/how-to/add-database-migration.md](docs/how-to/add-database-migration.md).

## Repository structure

| Path | Purpose |
| ---- | ------- |
| `src/fr_core/` | Shared `AppSettings`, `FrameIncomingMessage`, `config_check` CLI |
| `src/fr_core/db/` | Shared SQLAlchemy metadata and Stage 2 ORM models |
| `alembic/` | Versioned database migrations |
| `docs/` | Human-readable documentation and moved reference assets |
| `infra/` | [`docker-compose.yml`](infra/docker-compose.yml) - local Postgres+pgvector, Redis, MinIO, Redpanda ([how-to](docs/how-to/run-local-stack.md)) |

## License

This project is licensed under the MIT License - see [LICENSE](LICENSE). Update the copyright line if you fork or publish under a different entity.

## Security

See [SECURITY.md](SECURITY.md) for how to report vulnerabilities responsibly.
