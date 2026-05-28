# Troubleshooting

Common issues when running the local pipeline (Stages 0–8).

For **why** these issues appeared during implementation and permanent fixes in code, see [Problems and solutions](problems-and-solutions.md).

## Docker / infrastructure

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `connection timeout` to Postgres | `docker compose ps` | `docker compose -f infra/docker-compose.yml up -d` |
| `verify-stage1.ps1` fails Kafka | Redpanda healthy? | `docker compose logs redpanda`; re-run script |
| MinIO 403 | Wrong keys in `.env` | Match `minioadmin` defaults in `.env.example` |

## Ingestion (Stage 3)

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `415` on upload | JPEG has `FF D8` … `FF D9` | Use valid JPEG; see [HTTP API](reference/http-ingestion-api.md) |
| `502` s3/kafka | Stack up? | Verify Stage 1; check `S3_ENDPOINT`, `KAFKA_BROKERS` |
| `401` | `AUTH_MODE=required` | Set `AUTH_MODE=disabled` locally or provide JWT |

## Worker (Stages 4–7)

| Symptom | Check | Fix |
| ------- | ----- | --- |
| Worker idle, no messages | Topic has data? | Ingest a frame first; check `WORKER_AUTO_OFFSET_RESET=earliest` |
| `invalid input value for enum` | Old code / ORM | Ensure `_pg_enum()` in `models.py`; restart worker |
| Match wrong identity | Stale enrollments in DB | Use unique test JPEGs; clean test rows |
| No `events` row | Not enough votes | Ingest `VOTE_MIN_MATCHES` frames; check `stage6.voting` audit |
| `vote_result: cooldown` | Expected after first event | Wait `EVENT_COOLDOWN_SECONDS` or use new device id in tests |

## Tests

| Symptom | Fix |
| ------- | --- |
| Integration skipped | Set `DATABASE_URL` in env; start Docker |
| Kafka consumer hang (old) | Use `WORKER_MAX_MESSAGES` + `request_id_filter` in tests |

## E2E (Stage 8)

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `python -m fr_e2e drills` fails | Stack is up? | Stage 8 drills require the stack, but intentionally point one dependency at an unreachable endpoint per drill |

## Useful queries

```sql
-- Pipeline trace for one upload
SELECT stage, status, message, detail_json
FROM audit_log
WHERE request_id = 'YOUR_REQUEST_ID'
ORDER BY id;

-- Recent events and notifications
SELECT e.request_id, e.recognition_status::text, n.status::text
FROM events e
LEFT JOIN notifications n ON n.event_id = e.id
ORDER BY e.created_at DESC
LIMIT 10;
```

## Getting help

1. [Stage reference](stages/README.md) for the stage you are on.
2. [Audit log stages](reference/audit-log-stages.md) to interpret `detail_json`.
3. [Full pipeline sequence](reference/full-pipeline-sequence.md) for expected order of operations.
