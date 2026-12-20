# How to run the worker (Stages 4–7)

> Stage reference: [stage-4](../stages/stage-4-worker-fetch.md) · [stage-5](../stages/stage-5-embeddings.md) · [stage-6](../stages/stage-6-voting.md) · [stage-7](../stages/stage-7-notifications.md)

The worker (`python -m fr_worker`) consumes `frames.incoming` and runs the full processing pipeline in one pass per message.

## Pipeline per message

| Step | Audit stage | What happens |
| ---- | ----------- | -------------- |
| 1 | `stage4.worker` | Fetch frame from MinIO (`S3_BUCKET_RAW`) |
| 2 | `stage5.match` | Embed JPEG; pgvector search → `matched` true/false |
| 3 | `stage6.voting` | Record vote in Redis; on consensus insert `events` (cooldown may suppress) |
| 4 | `stage7.notify` | For **new** events only: one `notifications` row + log dispatch |

Detail: [Stage 4](../stages/stage-4-worker-fetch.md) · [Stage 5](../stages/stage-5-embeddings.md) · [Stage 6](../stages/stage-6-voting.md) · [Stage 7](../stages/stage-7-notifications.md).

## Prerequisites

```powershell
docker compose -f infra/docker-compose.yml up -d
copy .env.example .env
.\.venv\Scripts\python -m alembic upgrade head
```

Optional — register a known face ([Register identities](register-identities.md) or [Enroll and match](enroll-and-match.md)):

```powershell
curl.exe -X POST "http://127.0.0.1:8000/identities/register" -H "X-Admin-Token: dev-admin-token" -F "display_name=Alice" -F "frame=@.\sample.jpg;type=image/jpeg"
# or: .\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\sample.jpg
```

Upload at least one frame via ingestion:

```powershell
.\.venv\Scripts\python -m fr_ingest
# POST JPEG to http://localhost:8000/ingest/frame — see run-ingestion-api.md
```

## Run the worker

```powershell
.\.venv\Scripts\python -m fr_worker
```

Bounded run (tests, CI):

```powershell
$env:WORKER_MAX_MESSAGES = "1"
$env:WORKER_IDLE_TIMEOUT_S = "30"
.\.venv\Scripts\python -m fr_worker
```

Stop it with Ctrl+C, or with SIGTERM as `docker stop` and service managers do. It finishes the frame in progress and hands its cameras over, so a new worker continues within seconds. If it crashes or is killed, Kafka notices after 10 seconds. Nothing is lost either way. After the computer slept, the worker reconnects and goes on by itself.

## Worker environment variables

| Variable | Purpose |
| -------- | ------- |
| `WORKER_GROUP_ID` | Kafka consumer group (default: `fr-worker`) |
| `WORKER_MAX_MESSAGES` | Exit after N valid messages |
| `WORKER_IDLE_TIMEOUT_S` | Stop polling after N seconds when `MAX_MESSAGES` set |
| `WORKER_AUTO_OFFSET_RESET` | `earliest` or `latest` |

Voting, matching, and notification settings come from [Configuration](../configuration.md) (`VOTE_*`, `MATCH_*`, `NOTIFICATION_*`).

## When a frame fails

- **Postgres, Redis or object storage is down:** the worker retries the same frame for `WORKER_RETRY_SECONDS`, then exits without committing it. It is read again on restart, so nothing is lost.
- **The worker hangs:** after 5 minutes without progress it ends itself with code 70, so that whatever started it can start it again. The frame is read again.
- **The frame itself is bad:** it is copied to `frames.failed`, recorded as `worker.failed` in `audit_log`, and skipped. List them with:

```powershell
docker compose -f infra/docker-compose.yml exec redpanda rpk topic consume frames.failed --brokers 127.0.0.1:9092 -o start:end
```

## Verify in Postgres

```powershell
docker compose -f infra/docker-compose.yml exec postgres psql -U app -d app -c `
  "SELECT stage, status, message FROM audit_log ORDER BY id DESC LIMIT 10;"
```

## Tests

```powershell
.\.venv\Scripts\python -m pytest tests\integration\test_stage4_worker_audit.py -m integration
.\.venv\Scripts\python -m pytest tests\integration\test_stage5_match.py -m integration
.\.venv\Scripts\python -m pytest tests\integration\test_stage6_voting.py -m integration
.\.venv\Scripts\python -m pytest tests\integration\test_stage7_notifications.py -m integration
```
