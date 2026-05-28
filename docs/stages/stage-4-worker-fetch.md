# Stage 4 — Worker fetch path

## Purpose

**Asynchronous processing** starts here: a Kafka consumer loads each job, downloads the JPEG from object storage, and records progress in `audit_log`. Later stages extend the same `process_incoming()` call; Stage 4 is the **fetch + trace** foundation.

## Gate

| Check | Evidence |
| ----- | -------- |
| Consume | Worker processes message from `frames.incoming` |
| Fetch | `audit_log` stage `stage4.worker` → `succeeded` with `bytes` in `detail_json` |
| Idempotency | Re-run same `request_id` does not duplicate successful fetch audit |

## Architecture

```mermaid
flowchart LR
  kafka[frames.incoming] --> worker[fr_worker]
  worker --> s3[(MinIO raw)]
  worker --> pg[(audit_log)]
```

## Sequence

```mermaid
sequenceDiagram
  participant Kafka
  participant W as fr_worker
  participant S3 as MinIO
  participant DB as audit_log

  Kafka->>W: FrameIncomingMessage
  W->>DB: stage4.worker STARTED
  W->>S3: get_object(s3_key)
  S3-->>W: JPEG bytes
  W->>DB: stage4.worker SUCCEEDED
  Note over W: Stages 5-7 continue in same call
```

## Consumer loop

`fr_worker.worker.run()`:

1. `poll` with timeout
2. Parse JSON → `FrameIncomingMessage`
3. Optional `request_id_filter` (tests)
4. `process_incoming()` 
5. **Manual commit** (`enable.auto.commit=False`)

Malformed messages are **committed and skipped** so poison pills do not block the partition.

## Audit: `stage4.worker`

| status | When |
| ------ | ---- |
| `started` | Before S3 GET (first processing only) |
| `succeeded` | Body read; includes `bytes` |
| `failed` | S3 or network error |

Example row:

```json
{
  "stage": "stage4.worker",
  "status": "succeeded",
  "detail_json": {
    "s3_key": "raw/dev1/front/2024/03/09/abc.jpg",
    "bytes": 12544
  }
}
```

Full reference: [Audit log stages](../reference/audit-log-stages.md)

## Idempotency

`already_succeeded(session, request_id=..., stage="stage4.worker")`:

- If true: **re-fetch** body from S3 for downstream stages but **do not** write duplicate `started`/`succeeded` fetch audits.

## Environment

| Variable | Purpose |
| -------- | ------- |
| `WORKER_GROUP_ID` | Consumer group |
| `WORKER_MAX_MESSAGES` | Bounded run (tests/CI) |
| `WORKER_IDLE_TIMEOUT_S` | Stop waiting when bounded |
| `WORKER_AUTO_OFFSET_RESET` | `earliest` / `latest` |

## Run

```powershell
.\.venv\Scripts\python -m fr_worker
```

How-to: [Run worker](../how-to/run-worker.md)

## SQL: verify fetch audit

```sql
SELECT id, stage, status, message, detail_json
FROM audit_log
WHERE request_id = 'YOUR_REQUEST_ID'
  AND stage = 'stage4.worker'
ORDER BY id;
```

## Failure modes

| Situation | Behavior |
| --------- | -------- |
| Missing object | `stage4.worker` → `failed`; exception propagates |
| Kafka lag | Normal; scale consumers by partition |
| Rebalance | At-least-once; idempotent audits prevent duplicate side effects |

## Tests

- `tests/unit/test_worker_process.py`
- `tests/integration/test_stage4_worker_audit.py`

## Next

[Stage 5 — Embeddings](stage-5-embeddings.md)
