# Architecture overview

For onboarding and a combined **high-level / low-level** narrative, read **[Design overview](design-overview.md)** first. Per-stage gates and file lists: **[Stage reference](stages/README.md)**.

## Purpose

This project implements a **local-first** pipeline for a face-recognition doorbell–style system: an edge device captures images; **ingestion, ML, identity matching, event state, and notifications** run as Python services against cloud-parity dependencies (PostgreSQL + pgvector, Redis, Kafka-compatible queue, S3-compatible object storage).

Detailed production topology, stack tables, and security guidance are in:

- [`references/FACE RECOGNITION_on_cloud.pdf`](references/FACE%20RECOGNITION_on_cloud.pdf)
- [`references/face_recognition_cloud_pipeline.docx`](references/face_recognition_cloud_pipeline.docx)

## Logical components (implemented)

```mermaid
flowchart LR
  edge[Edge_device]
  ingest[fr_ingest]
  queue[Kafka_Redpanda]
  worker[fr_worker]
  obj[MinIO_S3]
  db[(PostgreSQL_pgvector)]
  cache[(Redis)]

  edge -->|HTTP| ingest
  ops[Operator_terminal] -->|register| ingest
  ingest --> obj
  ingest --> queue
  ingest --> db
  queue --> worker
  worker --> obj
  worker --> db
  worker --> cache
```

| Component | Package / path | Responsibility |
| --------- | -------------- | -------------- |
| Shared library | `fr_core` | Settings, schemas, DB models, embeddings, voting, notifications |
| Ingestion API | `fr_ingest` | `POST /ingest/frame` or `/ingest/video` → MinIO + Kafka; visit poll; `/identities*` |
| ML worker | `fr_worker` | Consume → fetch → `embed_all` match and things found → temporal vote **or** visit aggregate → event → notify |
| Object store | MinIO (local) | Raw frames (`S3_BUCKET_RAW`) |
| Database | Postgres 16 + pgvector | Persistent state (identities + embeddings written by register/enroll) |
| Cache | Redis 7 | Ingest idempotency, recent faces and cooldowns per camera (`fr:camera:*`), visit aggregates (`fr:visit:*`) |

## Worker processing stages

Each Kafka message triggers one `process_incoming()` call:

| Order | Audit stage | Function |
| ----- | ----------- | -------- |
| 1 | `stage4.worker` | Fetch JPEG from MinIO |
| 2 | `stage5.match` | Embed + pgvector search; things and animals found ([how-to](how-to/things-and-animals.md)) |
| 3 | `stage6.voting` | Redis consensus per person; maybe insert `events` |
| 3b | `stage6.things` | Photos without a visit: a kind seen in enough photos is reported once, as an `object_detection` event |
| 4 | `stage7.notify` | One `notifications` row + log dispatch (new events only) |

## Shared library: `fr_core`

Single source of truth for:

- **Settings** — `AppSettings` / `DatabaseSettings`
- **Wire formats** — `FrameIncomingMessage`
- **Persistence models** — `src/fr_core/db/models.py`
- **Cross-cutting domains** — `embeddings/`, `detection/` (things and animals), `voting/`, `notifications/`

Application services import these types instead of duplicating field names.

## Documentation map

| Topic | Location |
| ----- | -------- |
| Tutorial | [Getting started](getting-started.md) |
| Per-stage reference | [stages/README.md](stages/README.md) |
| Env vars | [Configuration](configuration.md) |
| Build phases | [Implementation roadmap](implementation-roadmap.md) |
| Operations | [how-to/README.md](how-to/README.md) |
| Register people (HTTP / tunnel) | [Register identities](how-to/register-identities.md) |
| Original specs | [references/README.md](references/README.md) |
