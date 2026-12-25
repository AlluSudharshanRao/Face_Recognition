# Documentation

This directory is the canonical documentation for the project, except the root [README](../README.md), which stays a short entry point.

Reference PDFs and Word sources live under [references/](references/README.md).

## Start here

| Audience | Document |
| -------- | -------- |
| **New to the repo** | [**Design overview**](design-overview.md) |
| **Per-stage detail (0–8)** | [**Stage reference**](stages/README.md) |
| **Wire formats & API** | [**Technical reference**](reference/README.md) |
| **End-to-end diagram** | [Full pipeline sequence](reference/full-pipeline-sequence.md) |
| **Hands-on tutorial** | [Getting started](getting-started.md) |

## Information architecture (Diataxis)

| Type | Purpose | Documents |
| ---- | ------- | --------- |
| **Tutorial** | Learning-oriented, hands-on first success | [Getting started](getting-started.md) |
| **Reference** | Exact facts (env, fields, stages) | [Configuration](configuration.md), [Glossary](glossary.md), [Stage reference](stages/README.md), [Roadmap](implementation-roadmap.md) |
| **Explanation** | Rationale and architecture | [Design overview](design-overview.md), [Architecture](architecture.md) |
| **How-to** | Task-oriented procedures | [How-to index](how-to/README.md) |

## All pages

| Document | Type | Description |
| -------- | ---- | ----------- |
| [Design overview](design-overview.md) | Explanation | HLD + LLD, pipeline audit stages, module map |
| [Stage reference](stages/README.md) | Reference | One page per stage 0–8 |
| [Getting started](getting-started.md) | Tutorial | End-to-end local setup through Stage 8 |
| [Configuration](configuration.md) | Reference | Environment variables, Kafka fields, tables |
| [Architecture](architecture.md) | Explanation | Component diagram, `fr_core` role |
| [Implementation roadmap](implementation-roadmap.md) | Reference / plan | Stages 0–8 and gates |
| [Glossary](glossary.md) | Reference | Domain and infrastructure terms |
| [Technical reference](reference/README.md) | Reference | HTTP API, Kafka, Redis, audit, S3 |
| [Troubleshooting](troubleshooting.md) | How-to | Common local dev issues |
| [Problems and solutions](problems-and-solutions.md) | Explanation | Issues faced per stage and how they were fixed |
| [Load test report](../loadtest/REPORT.md) | Reference | How many cameras it handles, and what the load test found |
| [Feedback and retraining (planned)](future/feedback-and-retraining.md) | Plan | Future feedback API, re-embedding, and retrain pipeline |
| [Liveness detection (planned)](future/liveness-detection.md) | Plan | Telling a live face from a photo; why a match must not unlock anything yet |
| [Multi-identity video](future/multi-identity-video.md) | Explanation | Design + status for multi-person visit / clip ingest |
| [Multi-identity visit and video](how-to/multi-identity-video.md) | How-to | Visit bursts, `POST /ingest/video`, tunnel testing |
| [Things and animals](how-to/things-and-animals.md) | How-to | What is found besides faces, what is kept, the dashboard, and the rules to watch or ignore each kind |
| [references/README.md](references/README.md) | Reference | PDF/DOCX specifications |

## How-to guides

| Guide | Stage |
| ----- | ----- |
| [Run local stack](how-to/run-local-stack.md) | 1 |
| [Add database migration](how-to/add-database-migration.md) | 2 |
| [Run ingestion API](how-to/run-ingestion-api.md) | 3 |
| [Run worker](how-to/run-worker.md) | 4–7 |
| [Enroll and match](how-to/enroll-and-match.md) | 5 |
| [Register identities (HTTP)](how-to/register-identities.md) | 5+ |
| [Things and animals](how-to/things-and-animals.md) | 5–7 |
| [**Use the dashboard**](how-to/use-the-dashboard.md) | — |
| [**Run in production**](how-to/run-in-production.md) | — |
| [Observability](how-to/observability.md) | — |
| [Temporal voting](how-to/temporal-voting.md) | 6 |
| [Notifications](how-to/notifications.md) | 7 |
| [Run E2E and failure drills](how-to/run-e2e.md) | 8 |

## Repository-level files (outside `docs/`)

| File | Purpose |
| ---- | ------- |
| [../CHANGELOG.md](../CHANGELOG.md) | User-facing changes |
| [../LICENSE](../LICENSE) | MIT |
| [../SECURITY.md](../SECURITY.md) | Vulnerability reporting |

## Conventions

- **Secrets:** never commit `.env`. Use [.env.example](../.env.example) for placeholders only.
- **Wire formats:** authoritative definitions in code (`src/fr_core/schemas.py`); [Configuration](configuration.md) mirrors them.
- **Versions:** document changes in [CHANGELOG.md](../CHANGELOG.md) under `[Unreleased]` until a release is tagged.
- **Stages:** when behavior changes, update the matching [stage page](stages/README.md) and linked how-to.
