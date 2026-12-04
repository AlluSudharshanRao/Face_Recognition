# Stage reference (Stages 0–8)

In-depth documentation for each implementation stage: **why it exists**, **how it works**, **diagrams**, **examples**, and **how to verify**.

| Stage | Title | Read |
| ----- | ----- | ---- |
| 0 | Configuration and contracts | [stage-0-config.md](stage-0-config.md) |
| 1 | Local infrastructure | [stage-1-local-stack.md](stage-1-local-stack.md) |
| 2 | Database schema | [stage-2-database.md](stage-2-database.md) |
| 3 | Ingestion API | [stage-3-ingestion.md](stage-3-ingestion.md) |
| 4 | Worker fetch | [stage-4-worker-fetch.md](stage-4-worker-fetch.md) |
| 5 | Embeddings and match | [stage-5-embeddings.md](stage-5-embeddings.md) |
| 6 | Temporal voting | [stage-6-voting.md](stage-6-voting.md) |
| 7 | Notifications | [stage-7-notifications.md](stage-7-notifications.md) |
| 8 | E2E and failure drills | [stage-8-e2e.md](stage-8-e2e.md) |

## Cross-cutting reference

| Topic | Document |
| ----- | -------- |
| End-to-end sequence | [Full pipeline sequence](../reference/full-pipeline-sequence.md) |
| HTTP API | [HTTP ingestion API](../reference/http-ingestion-api.md) |
| Register people | [Register identities](../how-to/register-identities.md) |
| Multi-identity visit / video | [How-to](../how-to/multi-identity-video.md) · [Design](../future/multi-identity-video.md) |
| Kafka JSON | [Kafka frame message](../reference/kafka-frame-message.md) |
| S3 keys | [S3 key layout](../reference/s3-key-layout.md) |
| Redis | [Redis key patterns](../reference/redis-key-patterns.md) |
| Audit trace | [Audit log stages](../reference/audit-log-stages.md) |
| Environment | [Configuration](../configuration.md) |

## How stages connect

```mermaid
flowchart TB
  subgraph s0 [Stage 0]
    settings[AppSettings]
    schema[FrameIncomingMessage]
  end
  subgraph s1 [Stage 1]
    docker[Docker Compose]
  end
  subgraph s2 [Stage 2]
    pg[(PostgreSQL)]
  end
  subgraph s3 [Stage 3]
    api[fr_ingest]
  end
  subgraph s47 [Stages 4-7]
    worker[fr_worker]
  end

  s0 --> s3
  s0 --> s47
  s1 --> s2
  s1 --> s3
  s2 --> s47
  s3 -->|Kafka + S3| s47
```

**Operational how-tos:** [how-to index](../how-to/README.md) · **Tutorial:** [Getting started](../getting-started.md) · **Lessons learned:** [Problems and solutions](../problems-and-solutions.md)
