# How to run E2E and failure drills (Stage 8)

Stage 8 provides a single CLI to validate the **full pipeline** and **degraded dependency** behavior without running the full pytest suite.

## Prerequisites

```powershell
docker compose -f infra/docker-compose.yml up -d
copy .env.example .env
.\.venv\Scripts\pip install -e ".[test]"
.\.venv\Scripts\python -m alembic upgrade head
```

## Commands

```powershell
# Full pipeline: enroll → ingest N frames → worker → verify DB
.\.venv\Scripts\python -m fr_e2e happy

# Failure drills (unreachable S3/Kafka/Postgres/Redis)
.\.venv\Scripts\python -m fr_e2e drills

# Both (exit code 1 if any step fails)
.\.venv\Scripts\python -m fr_e2e all

# JSON output for CI artifacts
.\.venv\Scripts\python -m fr_e2e all --json
```

`N` = `VOTE_MIN_MATCHES` from `.env` (default 3).

## What happy path checks

| Check | Meaning |
| ----- | ------- |
| `one_event` | Exactly one `events` row for test device |
| `one_notification` | One `notifications` row linked to event |
| `notification_sent` | Notification `status=sent` |
| `audit_stage4.worker` … `stage7.notify` | All audit stages `succeeded` on consensus frame |
| `event_matched_identity` | Event points at enrolled identity |

## Failure drills

| Drill | Simulates | Expected |
| ----- | --------- | -------- |
| `ingest_s3_unreachable` | Bad `S3_ENDPOINT` | HTTP **502**, s3 in detail |
| `ingest_kafka_unreachable` | Bad `KAFKA_BROKERS` | HTTP **502**, kafka in detail |
| `worker_postgres_unreachable` | Bad `DATABASE_URL` | An error the worker **retries**; afterwards the same frame succeeds |
| `worker_redis_unreachable` | Bad `REDIS_URL` | An error the worker **retries**; afterwards the same frame succeeds |

Drills use the closed port `127.0.0.1:59999` — your running Compose stack is not stopped.

## Pytest

```powershell
.\.venv\Scripts\python -m pytest tests\integration\test_stage8_e2e.py -m integration
```

## Related

- [Stage 8 reference](../stages/stage-8-e2e.md)
- [Full pipeline sequence](../reference/full-pipeline-sequence.md)
