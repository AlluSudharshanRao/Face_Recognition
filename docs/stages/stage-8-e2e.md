# Stage 8 — E2E script and failure drills

## Purpose

Provide a **single operator entrypoint** to prove the full Stages 3–7 path works on a local stack, and that the system **fails clearly** when major dependencies are unavailable.

## Gate

| Check | Command |
| ----- | ------- |
| Happy path | `python -m fr_e2e happy` → exit 0, all DB checks true |
| Failure drills | `python -m fr_e2e drills` → all four drills PASS |
| Pytest | `pytest tests/integration/test_stage8_e2e.py -m integration` |

## Architecture

```mermaid
flowchart TB
  cli[python -m fr_e2e]
  cli --> happy[happy.py]
  cli --> drills[drills.py]
  happy --> ingest[TestClient fr_ingest]
  happy --> worker[fr_worker.run]
  happy --> verify[verify.py SQL checks]
  drills --> bad[Unreachable host:port overrides]
```

## Happy path sequence

```mermaid
sequenceDiagram
  participant CLI as fr_e2e
  participant PG as PostgreSQL
  participant Ing as fr_ingest
  participant S3 as MinIO
  participant K as Kafka
  participant W as fr_worker

  CLI->>PG: enroll_identity
  loop VOTE_MIN_MATCHES times
    CLI->>Ing: POST /ingest/frame
    Ing->>S3: put
    Ing->>K: produce
    CLI->>W: run_worker (1 msg)
    W->>PG: audit + vote + event + notify
  end
  CLI->>PG: verify counts + audit stages
```

## Key artifacts

| Path | Role |
| ---- | ---- |
| `src/fr_e2e/happy.py` | `run_happy_path()` |
| `src/fr_e2e/drills.py` | `run_all_drills()` |
| `src/fr_e2e/verify.py` | SQL assertions |
| `src/fr_e2e/__main__.py` | CLI |
| `src/fr_worker/db.py` | `reset_engine_for_tests()` for drills |

## CLI examples

```powershell
.\.venv\Scripts\python -m fr_e2e happy
.\.venv\Scripts\python -m fr_e2e drills
.\.venv\Scripts\python -m fr_e2e all --json
```

Sample happy JSON (`--json`):

```json
{
  "happy_path": {
    "ok": true,
    "device_id": "e2e-a1b2c3d4",
    "identity_id": "550e8400-e29b-41d4-a716-446655440000",
    "request_ids": ["...", "...", "..."],
    "event_request_id": "...",
    "checks": {
      "one_event": true,
      "one_notification": true,
      "notification_sent": true,
      "audit_stage4.worker": true,
      "audit_stage5.match": true,
      "audit_stage6.voting": true,
      "audit_stage7.notify": true,
      "event_matched_identity": true
    },
    "message": "happy path passed"
  }
}
```

## Failure drill design

Drills **do not stop Docker**. They override settings to impossible endpoints:

- Ingest drills: FastAPI `dependency_overrides` + fresh TestClient
- Worker drills: real upload first, then bad `DATABASE_URL` or `REDIS_URL`

This validates error surfaces operators will see in production misconfiguration.

## Tests

- `tests/integration/test_stage8_e2e.py`

## How-to

[Run E2E and failure drills](../how-to/run-e2e.md)

## Pipeline complete

Stages 0–8 local implementation is complete. Production hardening (real ONNX, push notifications, K8s) builds on the same contracts documented in [reference](../reference/README.md).
