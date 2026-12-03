# Technical reference

Authoritative wire formats and cross-cutting contracts. Code remains the source of truth; these pages explain them for readers.

| Document | Contents |
| -------- | -------- |
| [HTTP ingestion API](http-ingestion-api.md) | `/ingest/frame`, `/ingest/result`, `/identities*`, headers, errors, examples |
| [Kafka frame message](kafka-frame-message.md) | `FrameIncomingMessage` JSON |
| [S3 key layout](s3-key-layout.md) | Raw frame object paths |
| [Redis key patterns](redis-key-patterns.md) | Idempotency, voting, cooldown |
| [Audit log stages](audit-log-stages.md) | Worker pipeline trace |
| [Full pipeline sequence](full-pipeline-sequence.md) | End-to-end sequence diagram |

Environment variables: [Configuration](../configuration.md).
