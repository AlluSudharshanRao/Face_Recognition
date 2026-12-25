# Design overview - onboarding

This document is the starting point for anyone new to the repository. It explains the complete system we are building, what exists in code today (Stages 0–8), and where to read next.

---

## 1. How to use this documentation

Read in this order:

1. This file — mental model of the full system plus the current implementation slice.
2. [Full pipeline sequence](reference/full-pipeline-sequence.md) — end-to-end sequence diagram (Stages 0–8).
3. [Stage reference](stages/README.md) — in-depth page per stage (diagrams, examples, gates).
4. [Technical reference](reference/README.md) — HTTP API, Kafka JSON, Redis keys, audit stages, S3 layout.
5. [Architecture](architecture.md) — component map.
6. [Implementation roadmap](implementation-roadmap.md) — staged delivery (Stages 0–8) and gates.
7. [Getting started](getting-started.md) — hands-on tutorial.
8. [Configuration](configuration.md) and [`.env.example`](../.env.example) — environment variables.
9. [How-to index](how-to/README.md) — operational runbooks.
10. [Glossary](glossary.md) — domain terms.
11. [references/README.md](references/README.md) — original product specs (PDF/DOCX).

---

## 2. High-level design - complete project (target)

### 2.1 Problem domain

We are building a doorbell-style face recognition system:

- An edge device (for example ESP32-CAM) captures images when motion is detected.
- Backend services validate frames, store them in object storage, run face detection, quality checks, embedding and identity matching, maintain per-camera state (temporal voting, events, cooldowns), and send notifications (push/SMS per rules).

The repository is local-first: we implement and verify against Docker-hosted equivalents (Postgres + pgvector, Redis, MinIO, Kafka/Redpanda) before moving to managed cloud services. The contracts (topic names, S3 key layout, DB schema, message JSON) stay stable across environments.

### 2.2 Logical architecture

```mermaid
flowchart LR
  edge[Edge_device]
  ingest[Ingestion_API]
  queue[Kafka_compatible]
  worker[ML_worker]
  obj[S3_compatible]
  db[(PostgreSQL_pgvector)]
  cache[(Redis)]
  notify[Notification_module]

  edge -->|HTTPS_multipart| ingest
  ingest -->|put_object| obj
  ingest -->|publish| queue
  queue --> worker
  worker -->|get_object| obj
  worker --> db
  worker --> cache
  worker --> notify
```

| Layer | Responsibility | Representative technology |
| ----- | -------------- | ------------------------- |
| Edge | Capture JPEG + metadata; call ingestion | ESP32-CAM, HTTPS client |
| Ingestion API | Auth (JWT when enabled), validate JPEG, write raw frame to object store, publish metadata + `s3_key` to queue, return `202 Accepted` | FastAPI (`fr_ingest`) |
| Queue | Decouple bursty uploads from ML processing | Kafka, Redpanda |
| ML worker | Fetch → embed faces and find things → match → vote → event → notify | Python (`fr_worker`) |
| Object store | Raw frames, crops, thumbnails, model artifacts | MinIO (local), S3 (cloud) |
| PostgreSQL + pgvector | Events, identities, embeddings, notifications, audit, feedback | Postgres 16 + pgvector |
| Redis | Idempotency, sliding vote windows, cooldowns | Redis 7 |
| Notifications | Build payload; dispatch (log stub locally; FCM/SMS later) | `fr_core.notifications` |

### 2.3 Primary data flows

1. **Upload path:** Edge → `POST /ingest/frame` → validate → put object in raw bucket → publish JSON to `frames.incoming` → respond `202` + `request_id`.
2. **Processing path:** Consumer reads message → fetch object by `s3_key` → embed faces and find things and animals (YOLOX-s) → pgvector search → record vote in Redis → on consensus insert `events` → dispatch notification → write `audit_log` per stage.
3. **Improvement path (future):** Owner marks correct/wrong → `feedback` stored → thresholds drive re-embedding or retraining. See [Feedback and retraining (planned)](future/feedback-and-retraining.md).

### 2.4 Source of truth by concern

| Concern | Where it lives |
| ------- | -------------- |
| Product / production topology, ML stages S1–S10, security, CI/CD | [`references/`](references/README.md) (PDF/DOCX) |
| Env var names and validation rules | `src/fr_core/settings.py` + [Configuration](configuration.md) |
| Kafka payload after ingestion | `src/fr_core/schemas.py` (`FrameIncomingMessage`) |
| Staged implementation order | [Implementation roadmap](implementation-roadmap.md) |
| Per-stage detail | [Stage reference](stages/README.md) |

---

## 3. Implemented pipeline (Stages 0–8)

Stages 0–8 implement the full local path from configuration through notifications, plus a Stage 8 E2E CLI and dependency failure drills.

| Stage | Summary | Detail |
| ----- | ------- | ------ |
| **0** | `AppSettings`, `FrameIncomingMessage`, `config_check` | [stage-0](stages/stage-0-config.md) |
| **1** | Docker Compose: Postgres, Redis, MinIO, Redpanda | [stage-1](stages/stage-1-local-stack.md) |
| **2** | Alembic + ORM schema | [stage-2](stages/stage-2-database.md) |
| **3** | FastAPI ingestion → MinIO + Kafka | [stage-3](stages/stage-3-ingestion.md) |
| **4** | Worker fetch → `audit_log` | [stage-4](stages/stage-4-worker-fetch.md) |
| **5** | Embeddings + pgvector enroll/match | [stage-5](stages/stage-5-embeddings.md) |
| **6** | Redis voting + `events` rows | [stage-6](stages/stage-6-voting.md) |
| **7** | Log notification + `notifications` rows | [stage-7](stages/stage-7-notifications.md) |
| **8** | E2E CLI + failure drills | [stage-8](stages/stage-8-e2e.md) |

### 3.1 Worker audit stages (single `process_incoming` call)

| Audit `stage` | Stage | Behavior |
| ------------- | ----- | -------- |
| `stage4.worker` | 4 | Fetch JPEG from MinIO |
| `stage5.match` | 5 | Embed; pgvector search; `matched` true/false; `things` found |
| `stage6.voting` | 6 | Redis vote; maybe insert `events` |
| `stage7.notify` | 7 | One notification per new event (log stub) |

Idempotency: each audit stage skips if a prior `succeeded` row exists for the same `request_id` + `stage`.

### 3.2 Capability matrix

| Capability | Status |
| ---------- | ------ |
| Config gate and shared settings | Done |
| Local infra (Compose) | Done |
| DB migrations + core tables | Done |
| HTTP ingestion + Kafka produce | Done |
| Worker consumer + audit trail | Done |
| pgvector enroll/match (deterministic stub embedder) | Done |
| HTTP identity registration (`/identities*`, `ADMIN_API_TOKEN`) | Done |
| Ingest match wait / `GET /ingest/result/{request_id}` | Done |
| Temporal voting + events | Done |
| Notification persistence (log channel) | Done |
| Optional InsightFace real embedder (`EMBEDDING_BACKEND=insightface`) | Done |
| Things and animals (YOLOX-s, 80 kinds), with alert rules per kind | Done — [how-to](how-to/things-and-animals.md) |
| ONNX sync from `S3_BUCKET_MODELS`, production push/SMS | Not yet |
| Feedback API, re-embedding loop, model retraining | Schema only — [planned doc](future/feedback-and-retraining.md) |
| Multi-identity video (doorbell wake → visit) | Phases 1–4 start (stills, visit_id, tracks, `/ingest/video`) — [multi-identity video](future/multi-identity-video.md) |
| MLflow + Prometheus + Grafana (local) | [Observability how-to](how-to/observability.md) |

---

## 4. Low-level design - `fr_core`

Shared library used by ingestion, worker, Alembic, and CLIs.

### 4.1 Module map

| Module | Role |
| ------ | ---- |
| `settings.py` | `AppSettings`, `DatabaseSettings`, `get_settings()` |
| `schemas.py` | `FrameIncomingMessage` |
| `config_check.py` | `python -m fr_core.config_check` |
| `db/models.py` | ORM models (all core tables) |
| `db/metadata.py` | SQLAlchemy naming conventions |
| `embeddings/` | Embedder, enroll, pgvector search |
| `detection/` | Things and animals: the YOLOX-s detector, the 80 kinds, their categories and names |
| `voting/` | Temporal voter, Redis store |
| `notifications/` | Dispatcher + persist helpers |
| `enroll.py` | CLI to enroll identities |

### 4.2 `fr_ingest`

| Module | Role |
| ------ | ---- |
| `app.py` | App wiring; ingest + identities routers |
| `identities.py`, `admin_auth.py` | Registration CRUD + admin token |
| `jpeg.py`, `s3_keys.py`, `auth.py`, `idempotency.py` | Validation and hardening |
| `deps.py` | S3, Kafka, Redis clients |

### 4.3 `fr_worker`

| Module | Role |
| ------ | ---- |
| `worker.py` | Kafka loop; stages 4–7 in `process_incoming()` |
| `db.py` | SQLAlchemy session + audit helpers |
| `events.py` | Persist `events` after voting commit |
| `deps.py` | S3 and Kafka consumer |

### 4.4 Packaging

- Python `>=3.11`; install: `pip install -e ".[test]"`.
- See [Configuration](configuration.md) for the full env var list.

---

## 5. Stage 8 — E2E and failure drills

| Deliverable | Location |
| ----------- | -------- |
| Happy-path runner | `python -m fr_e2e happy` |
| Dependency failure drills | `python -m fr_e2e drills` |
| Detail | [stage-8-e2e.md](stages/stage-8-e2e.md), [run-e2e how-to](how-to/run-e2e.md) |

---

## 6. One-paragraph summary for newcomers

This repo implements a **local-first face-recognition pipeline**: edge devices upload JPEGs to **`fr_ingest`**, which stores frames in **MinIO** and publishes **`FrameIncomingMessage`** jobs to **Kafka**; **`fr_worker`** consumes jobs, fetches images, matches enrolled faces with **pgvector**, applies **Redis temporal voting** to commit **`events`**, and writes **`notifications`** via a **log stub**. Shared contracts live in **`fr_core`**; infrastructure runs via **`infra/docker-compose.yml`**; schema is versioned with **Alembic**. Read [Stage reference](stages/README.md) for gates and verification per stage.
