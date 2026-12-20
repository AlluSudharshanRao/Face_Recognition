# Glossary

Domain and infrastructure terms used across this repository.

| Term | Meaning |
| ---- | ------- |
| **Edge device** | Camera hardware (e.g. ESP32-CAM) that captures frames and calls the ingestion API. |
| **Ingestion** | HTTP service that accepts uploads, validates them, stores raw bytes in object storage, and enqueues work on Kafka. |
| **`frames.incoming`** | Kafka topic for validated frame jobs; payload shape is `FrameIncomingMessage` in code. |
| **MinIO** | S3-compatible object storage used locally; maps to S3 in cloud deployments. |
| **pgvector** | PostgreSQL extension for storing and querying vector embeddings (similarity search). |
| **Redpanda / Kafka** | Log-based message broker; workers consume frame jobs asynchronously. |
| **Redis** | In-memory store for ephemeral state: voting windows, cooldowns, open visits, repeated uploads. |
| **Stage gate** | A checklist that must pass before starting the next implementation stage. |
| **Temporal voting** | Aggregating recognition results over several consecutive frames before committing an identity/event. |
| **Cooldown** | Redis-backed window after an event commit; suppresses duplicate events for the same identity/camera. |
| **`request_id`** | Correlation id for one uploaded frame; returned in HTTP 202 and used in `audit_log`. |
| **`audit_log`** | Append-only trace of pipeline stages (`stage4.worker` … `stage7.notify`) per `request_id`. |
| **`fr_core`** | Shared Python package: settings, schemas, DB models, embeddings, voting, notifications. |
| **`fr_ingest`** | FastAPI service: frame ingest, match-result poll, identity registration (Stage 3/5). |
| **`fr_worker`** | Kafka consumer implementing Stages 4–7. |
| **Registration API** | `/identities*` on `fr_ingest` — create/enroll known people via HTTP (admin token). Does not open a camera. |
| **`ADMIN_API_TOKEN`** | Shared secret for registration routes (`X-Admin-Token` or Bearer). |
| **Per-frame match** | Single-frame result from `stage5.match` (via `wait_seconds` or `/ingest/result`). Distinct from multi-frame **temporal voting** events. |
| **`feedback`** | Human correction on an event (confirm/reject/label/ignore). Table exists; API and processing loops are [planned](future/feedback-and-retraining.md). |
| **Re-embedding loop** | Updating `identity_embeddings` from confirmed crops or feedback (not implemented). |
| **Retraining loop** | Offline train → deploy new model artifact (not implemented). |
