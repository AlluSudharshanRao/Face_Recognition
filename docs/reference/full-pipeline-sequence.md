# Full pipeline sequence (Stages 0–8)

End-to-end path from edge upload to notification, assuming enrolled identity and consensus reached.

```mermaid
sequenceDiagram
  autonumber
  participant Edge as Edge_device
  participant Ingest as fr_ingest
  participant Redis as Redis
  participant S3 as MinIO
  participant Kafka as frames.incoming
  participant Worker as fr_worker
  participant PG as PostgreSQL
  participant Log as Log_stub

  Edge->>Ingest: POST /ingest/frame
  Ingest->>S3: PUT raw/{...}/{request_id}.jpg
  Ingest->>Kafka: FrameIncomingMessage
  Ingest-->>Edge: 202 request_id, s3_key

  Kafka->>Worker: poll message
  Worker->>S3: GET by s3_key
  Worker->>PG: audit stage4.worker succeeded

  Worker->>Worker: embed frame
  Worker->>PG: pgvector search identity_embeddings
  Worker->>PG: audit stage5.match succeeded

  Worker->>Redis: LPUSH vote
  Note over Worker,Redis: Repeat until VOTE_MIN_MATCHES
  Worker->>PG: INSERT events
  Worker->>Redis: SET cooldown, DEL vote list
  Worker->>PG: audit stage6.voting commit_match

  Worker->>Log: dispatch notification payload
  Worker->>PG: INSERT notifications (sent)
  Worker->>PG: audit stage7.notify succeeded
  Worker->>Kafka: commit offset
```

## Data stores touched per happy path

| Store | Writes |
| ----- | ------ |
| MinIO | Raw JPEG (ingest) |
| Kafka | One message (ingest) |
| Postgres `audit_log` | Up to 4 succeeded stages per request |
| Postgres `events` | One row on consensus (first time in cooldown window) |
| Postgres `notifications` | One row per new event |
| Redis | Votes during window; cooldown key after commit |

## Related reading

- [HTTP ingestion API](http-ingestion-api.md)
- [Stage reference](../stages/README.md)
