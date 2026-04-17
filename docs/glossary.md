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
| **Redis** | In-memory store for ephemeral state: voting windows, cooldowns, rate limits. |
| **Stage gate** | A checklist that must pass before starting the next implementation stage. |
| **Temporal voting** | Aggregating recognition results over several consecutive frames before committing an identity/event. |
| **`fr_core`** | Shared Python package: settings, schemas, small CLIs used by multiple services. |
