# Design overview — onboarding

This document is the **starting point** for anyone new to the repository. It explains the **complete system** we are building (high-level design), what **exists in code today** (low-level design of Stage 0), and **where to read next**.

---

## 1. How to use this documentation

Read in this order:

1. **This file** — mental model of the full system + current implementation slice.  
2. [Architecture](architecture.md) — diagram and pointers to shared library usage.  
3. [Implementation roadmap](implementation-roadmap.md) — staged delivery (Stages 0–8) and gates.  
4. [Configuration](configuration.md) and [`.env.example`](../.env.example) — every environment variable and the Kafka message field reference.  
5. [Glossary](glossary.md) — domain and infrastructure terms.  
6. [references/README.md](references/README.md) — original product specs (PDF/DOCX) for production depth.

---

## 2. High-level design — complete project (target)

### 2.1 Problem domain

We are building a **doorbell-style face recognition** system:

- An **edge device** (e.g. ESP32-CAM) captures images when motion is detected.
- **Backend services** validate frames, store them in **object storage**, run **face detection**, **quality checks**, **embedding** and **identity matching**, maintain **per-camera state** (temporal voting, events, cooldowns), and send **notifications** (push/SMS per rules).

The repository is **local-first**: we implement and verify against **Docker-hosted** equivalents (Postgres + pgvector, Redis, MinIO, Kafka/Redpanda) before moving to managed cloud services. The **contracts** (topic names, S3 key layout, DB schema, message JSON) stay stable across environments.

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
  notify[Notification_service]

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
| ----- | -------------- | --------------------------- |
| Edge | Capture JPEG + metadata; call ingestion | ESP32-CAM, HTTPS client |
| Ingestion API | Auth (JWT when enabled), validate JPEG, cheap checks, write **raw** frame to object store, publish **metadata + s3_key** to queue, return **202 Accepted** | FastAPI, S3 SDK, Kafka producer |
| Queue | Decouple bursty uploads from ML processing | Kafka, Redpanda |
| ML worker | Consume job → fetch object → detect → quality → align → embed → vector search → voting/rules → persist | Python, ONNX, OpenCV / InsightFace, etc. |
| Object store | Raw frames, crops, thumbnails, model artifacts | MinIO (local), S3 (cloud) |
| PostgreSQL + pgvector | Events, identities, notifications, audit, feedback; vector similarity | Managed Postgres or local container |
| Redis | Sliding windows, event state, cooldowns, optional rate limits | Redis 7 |
| Notifications | Build payload; dispatch FCM / APNs / SMS (or log stub locally) | Dedicated service or module |

### 2.3 Primary data flows

1. **Upload path:** Edge → `POST /ingest/frame` → validate → **PutObject** (raw bucket) → **Produce** JSON to `frames.incoming` → response **202** + `request_id`.  
2. **Processing path:** Consumer reads message → **GetObject** by `s3_key` → ML pipeline → writes **audit** / **vector** / **event** data → updates **Redis** state → triggers or enqueues **notification**.  
3. **Improvement path (later):** Owner marks correct/wrong → **feedback** stored → thresholds drive re-embedding or retraining (per reference specifications).

### 2.4 Source of truth by concern

| Concern | Where it lives |
| ------- | -------------- |
| Product / production topology, ML stages S1–S10, security, CI/CD | [`references/`](references/README.md) (PDF/DOCX) |
| Env var names and validation rules | `src/fr_core/settings.py` + [Configuration](configuration.md) |
| Kafka payload after ingestion | `src/fr_core/schemas.py` (`FrameIncomingMessage`) |
| Staged implementation order | [Implementation roadmap](implementation-roadmap.md) |

---

## 3. High-level design — implemented so far (Stages 0–1)

**Stages 0–1 do not run the application pipeline yet** (no ingestion API or ML worker). Stage 0 establishes **contracts** and **tooling**; Stage 1 runs **local dependencies** in Docker (Postgres, Redis, MinIO, Kafka-compatible broker) so development matches the intended topology.

| Capability | Status |
| ---------- | ------ |
| Installable Python package (`pyproject.toml`, `src/` layout) | Done |
| Typed, validated **application settings** (`AppSettings`) | Done |
| Typed **Kafka message** model for post-ingestion jobs (`FrameIncomingMessage`) | Done |
| CLI **config gate** (`python -m fr_core.config_check`) | Done |
| Docker Compose / live Postgres, Redis, MinIO, Kafka | Done ([`infra/docker-compose.yml`](../infra/docker-compose.yml), [run local stack](how-to/run-local-stack.md)) |
| HTTP ingestion API, ML worker, notifications | Not yet (Stages 3–7) |

---

## 4. Low-level design — `fr_core` (Stage 0 codebase)

All paths below are relative to the **repository root**.

### 4.1 Packaging (`pyproject.toml`)

- **Build:** `setuptools`, packages discovered under `src/`.  
- **Runtime deps:** `pydantic`, `pydantic-settings` (typed settings + validation).  
- **Python:** `>=3.11`.  
- **Install:** `pip install -e .` from the repo root so `import fr_core` works in a venv.

### 4.2 Module map

| Module | Role |
| ------ | ---- |
| `src/fr_core/settings.py` | `AppSettings`, `get_settings()`, URL redaction for logs |
| `src/fr_core/schemas.py` | `FrameIncomingMessage` — wire format for `frames.incoming` |
| `src/fr_core/config_check.py` | Runnable gate: instantiate settings, print redacted JSON or exit 1 |
| `src/fr_core/__init__.py` | Package version string |

### 4.3 `AppSettings` behavior

- **Sources:** process environment plus optional `.env` and `.env.local` (UTF-8); unknown env keys are ignored (`extra="ignore"`).  
- **Aliases:** Each field uses `validation_alias` matching the **environment variable name** (e.g. `DATABASE_URL`).  
- **Required fields:** Most integration settings have **no default** — omission causes a **validation error** at instantiation (fail-fast).  
- **Defaults:** Examples include `APP_ENV=local`, `KAFKA_TOPIC_FRAMES_INCOMING=frames.incoming`, `LOG_LEVEL=INFO`, `AUTH_MODE=required`.  
- **Auth rule:** `@model_validator` after construction: if `AUTH_MODE=required`, `JWT_PUBLIC_KEY_PEM` must be non-empty. For early local work, `.env.example` sets `AUTH_MODE=disabled` so keys are not required until ingestion implements JWT.  
- **`redacted_summary()`:** Returns only safe fields for stdout; uses `_host_only()` to strip `user:password@` from URLs.  
- **`get_settings()`:** `@lru_cache` — parse once per process for servers.

### 4.4 `FrameIncomingMessage`

- Pydantic `BaseModel` for **JSON** on Kafka topic `frames.incoming` (topic name configurable via `KAFKA_TOPIC_FRAMES_INCOMING`).  
- **Design choice:** `s3_key` references the object in the raw bucket; **image bytes are not** placed on the topic.  
- Fields: `request_id`, `device_id`, `camera_name`, `timestamp_ms`, `s3_key`, optional `location`, optional `quality_hints`.

### 4.5 `config_check` CLI

- Entrypoint: `python -m fr_core.config_check`.  
- Success: prints `config_check: OK` and indented JSON from `redacted_summary()`.  
- Failure: prints `config_check: FAILED` to stderr and exits with code **1**.

### 4.6 `.env.example`

- Lists all variables required for the gate with **local placeholders**.  
- Must be copied to `.env` (gitignored) for local development; never commit secrets.

---

## 5. Low-level design — upcoming components (planned)

These artifacts are **not** in the tree yet (beyond Stage 1); names may change when implemented.

| Stage | Typical deliverables |
| ----- | --------------------- |
| 1 | `infra/docker-compose.yml` — Postgres+pgvector, Redis, MinIO, Redpanda/Kafka |
| 2 | Alembic (or equivalent) migrations — `events`, `identities`, `notifications`, `audit_log`, `feedback` |
| 3 | FastAPI ingestion — `POST /ingest/frame`, S3 put, Kafka produce |
| 4 | ML worker consumer — detect, quality gates, `audit_log` |
| 5 | Embeddings + pgvector search — enroll, match, thresholding |
| 6 | Redis temporal voting + event state machine + `events` rows |
| 7 | Notification stub + `notifications` persistence |
| 8 | E2E simulator script + dependency failure drills |

**Future runtime flow (detail):** Ingestion validates multipart upload → writes object under a deterministic key convention → produces `FrameIncomingMessage` JSON. Worker consumes → `GetObject` → runs ML stages → writes DB and Redis → notifier creates `notifications` rows and dispatches or logs.

---

## 6. One-paragraph summary for newcomers

The **full project** is a multi-service face-recognition pipeline backed by object storage, a Kafka-compatible queue, PostgreSQL (with pgvector), Redis, and notifications—specified in depth under **`docs/references/`**. **So far**, the repo implements **Stage 0** (`fr_core`: `AppSettings`, `FrameIncomingMessage`, `config_check` CLI) and **Stage 1** ([`infra/docker-compose.yml`](../infra/docker-compose.yml): local Postgres+pgvector, Redis, MinIO, Redpanda with buckets and the `frames.incoming` topic). **Application services** (ingestion API, ML worker, notifier) are not implemented yet.
