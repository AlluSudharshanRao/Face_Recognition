# Documentation

This directory is the canonical documentation for the project, except the root [README](../README.md), which stays a short entry point.

Reference PDFs and Word sources live under [references/](references/README.md).

## Start here

| Audience | Document |
| -------- | -------- |
| **New to the repo** | [**Design overview - onboarding**](design-overview.md) (full vision + implemented stages + reading order) |

## Information architecture (Diataxis)

We follow the [Diataxis](https://diataxis.fr/) model so readers know what kind of document they are reading:

| Type | Purpose | Documents |
| ---- | ------- | --------- |
| **Tutorial** | Learning-oriented, hands-on first success | [Getting started](getting-started.md) |
| **Reference** | Information-oriented, exact facts (env, fields) | [Configuration](configuration.md), [Glossary](glossary.md) |
| **Explanation** | Understanding-oriented, rationale and architecture | [Design overview](design-overview.md), [Architecture](architecture.md) |
| **How-to** | Task-oriented procedures (operate, debug, extend) | [Run local stack (Stage 1)](how-to/run-local-stack.md), [Add database migration (Stage 2)](how-to/add-database-migration.md), [how-to index](how-to/README.md) |

## All pages

| Document | Type | Description |
| -------- | ---- | ----------- |
| [Design overview](design-overview.md) | Explanation | HLD + LLD, onboarding, pointers to the rest |
| [Getting started](getting-started.md) | Tutorial | Prerequisites, layout, config gate, migrations |
| [Configuration](configuration.md) | Reference | Environment variables, Kafka message fields, migration commands |
| [Architecture](architecture.md) | Explanation | Component diagram, `fr_core` role, doc map |
| [Implementation roadmap](implementation-roadmap.md) | Reference / plan | Stages 0-8 and verification gates |
| [Glossary](glossary.md) | Reference | Domain and infrastructure terms |
| [references/README.md](references/README.md) | Reference | Inventory of PDF/DOCX specifications |

## Repository-level files (outside `docs/`)

| File | Purpose |
| ---- | ------- |
| [../CHANGELOG.md](../CHANGELOG.md) | [Keep a Changelog](https://keepachangelog.com/) - user-facing changes |
| [../LICENSE](../LICENSE) | SPDX: MIT (update copyright line if you fork) |
| [../SECURITY.md](../SECURITY.md) | Vulnerability reporting |

## Conventions

- **Secrets:** never commit real credentials. Use [.env.example](../.env.example) for names and safe placeholders only.
- **Wire formats:** authoritative definitions live in code (`src/fr_core/schemas.py`); [Configuration](configuration.md) mirrors them for readers.
- **Versions:** document notable behavior or config changes in [CHANGELOG.md](../CHANGELOG.md) under `[Unreleased]` until a release is tagged.
- **Doc types:** follow [Diataxis](https://diataxis.fr/) - tutorials teach a path, reference pages are tables and facts, explanation pages are rationale and architecture, and how-tos live under [how-to/](how-to/README.md).
