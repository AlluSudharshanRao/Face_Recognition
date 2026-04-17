# Architecture overview

For onboarding and a combined **high-level / low-level** narrative (including what is implemented today), read **[Design overview](design-overview.md)** first.

## Purpose

This project implements a **local-first** pipeline for a face-recognition doorbell–style system: an edge device captures images; **ingestion, ML, identity matching, event state, and notifications** are implemented as services with cloud-parity dependencies (PostgreSQL + pgvector, Redis, Kafka-compatible queue, S3-compatible object storage).

Detailed production topology, stack tables, and security guidance are in the reference documents:

- [`references/FACE RECOGNITION_on_cloud.pdf`](references/FACE%20RECOGNITION_on_cloud.pdf)
- [`references/face_recognition_cloud_pipeline.docx`](references/face_recognition_cloud_pipeline.docx)

## Logical components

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

## Shared library: `fr_core`

`src/fr_core` is the **single source of truth** for:

- **Settings** — env var names and validation (`AppSettings`).
- **Wire formats** — e.g. `FrameIncomingMessage` for the `frames.incoming` topic.

Application services (ingestion API, ML worker, notifier) should import these types instead of duplicating field names.

## Documentation map

| Topic | Location |
| ----- | -------- |
| Local setup | [Getting started](getting-started.md) |
| Env vars | [Configuration](configuration.md) |
| Build phases | [Implementation roadmap](implementation-roadmap.md) |
| Original specs | [references/README.md](references/README.md) |
