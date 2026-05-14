# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Stage 1:** `infra/docker-compose.yml` (Postgres 16 + pgvector, Redis 7, MinIO, Redpanda), `infra/postgres/init/01-extensions.sql`, bucket and Kafka topic init services, `infra/README.md`, [docs/how-to/run-local-stack.md](docs/how-to/run-local-stack.md)
- **Stage 2:** Alembic migration stack (`alembic.ini`, `alembic/`), shared SQLAlchemy metadata/models in `src/fr_core/db/`, initial schema for `identities`, `events`, `notifications`, `audit_log`, and `feedback`, plus [docs/how-to/add-database-migration.md](docs/how-to/add-database-migration.md)

### Changed

- `README.md`, `docs/getting-started.md`, `docs/implementation-roadmap.md`, `docs/design-overview.md`, `docs/configuration.md`, `docs/README.md`, `docs/how-to/README.md` for Stage 1-2

### Removed

- `CONTRIBUTING.md` and `docs/contributing.md` (personal org project; no external contributor guide)
- `infra/.gitkeep` (replaced by real Compose layout)

## [0.1.0] - 2026-04-16

### Added

- `fr_core` package: `AppSettings`, `FrameIncomingMessage`, `python -m fr_core.config_check`
- `pyproject.toml`, `.env.example`, `.gitignore`
- Documentation under `docs/` (design overview, getting started, configuration, architecture, roadmap)
- Reference materials under `docs/references/` (PDF/DOCX)

<!-- After the first public release, add compare/version links at the bottom of this file. -->
