# Problems faced and solutions (by stage)

This document records **real issues** encountered while building Stages 0–8 locally: symptoms, root causes, fixes, and how to avoid recurrence. It complements [Troubleshooting](troubleshooting.md) (quick lookup) with **implementation history**.

For gates and design intent per stage, see [Stage reference](stages/README.md).

---

## Stage 0 — Configuration and contracts

### Problem: Services start with missing secrets and fail mid-request

**Symptom:** Ingestion or worker crashes on first S3/DB call with obscure connection errors.

**Root cause:** Partial configuration loaded; no single validation point.

**Solution:** Central `AppSettings` with required fields and `python -m fr_core.config_check` as the Stage 0 gate. `redacted_summary()` logs safe fields only.

**Prevention:** Run `config_check` in CI and before starting services. Copy `.env.example` → `.env`.

---

### Problem: Alembic needs DB URL but not full app config

**Symptom:** Migrations fail if Kafka/Redis env vars are unset in minimal CI jobs.

**Root cause:** One settings class for everything.

**Solution:** `DatabaseSettings` reads only `DATABASE_URL`; Alembic `env.py` uses that subset.

**Prevention:** Migration workflows document `DATABASE_URL` only in [add-database-migration](how-to/add-database-migration.md).

---

## Stage 1 — Local infrastructure

### Problem: `verify-stage1.ps1` hung on Kafka consume

**Symptom:** Gate script never finished; stuck after “produce” step.

**Root cause:** Topic `frames.incoming` has **multiple partitions**. A consume without partition offset can wait on an empty partition while the message lives on another partition.

**Solution:** Parse the partition from `rpk topic produce` output and consume with `-p <partition> -o -1 -n 1` on that partition only.

```powershell
# See infra/verify-stage1.ps1 — partition-aware consume
```

**Prevention:** Integration tests that produce/consume Kafka should be partition-aware or use a unique consumer group + `earliest` with a fresh topic.

---

### Problem: MinIO verification failed in `mc` container

**Symptom:** Shell pipeline using `grep` failed inside minimal `mc` image.

**Root cause:** Image entrypoint and tooling differ; `grep` not available or wrong invocation.

**Solution:** Use `/bin/sh` with `read` and string compare instead of `grep` for put/get validation.

**Prevention:** Keep gate checks to POSIX shell primitives inside init images.

---

### Problem: Integration tests skip or timeout — “Postgres not reachable”

**Symptom:** `connection timeout expired` on `localhost:5432`; `alembic upgrade` fails.

**Root cause:** Docker Desktop not running, Compose stack not started, **or** `DATABASE_URL` still points at host `5432` while a native Windows Postgres owns that port and Compose publishes on **5433**.

**Solution:** `docker compose -f infra/docker-compose.yml up -d`, wait for health; set `DATABASE_URL=...@localhost:5433/...` per `.env.example`.

**Prevention:** Document host port **5433** in [run local stack](how-to/run-local-stack.md) and [troubleshooting](troubleshooting.md).

---

## Stage 2 — Database

### Problem: SQLAlchemy wrote enum **names** instead of **values**

**Symptom:** Integration tests failed with:

```text
invalid input value for enum audit_status: "SUCCEEDED"
invalid input value for enum identity_status: "ACTIVE"
```

Postgres enums were created with lowercase values (`succeeded`, `active`).

**Root cause:** SQLAlchemy 2 `Enum(IdentityStatus, ...)` bound Python member **names** by default, not `.value`.

**Solution:** `_pg_enum()` helper in `src/fr_core/db/models.py`:

```python
Enum(enum_cls, name=name, values_callable=lambda members: [m.value for m in members])
```

**Prevention:** Any new Postgres enum column must use `_pg_enum()`. Integration tests against real Postgres catch this; SQLite would not.

---

## Stage 3 — Ingestion API

### Problem: Tests failed — invalid JPEG

**Symptom:** `415` or validation errors in unit/integration tests.

**Root cause:** Minimal fake bytes lacked JPEG **EOI** marker (`FF D9`).

**Solution:** Test fixtures use `b"\xff\xd8" + payload + b"\xff\xd9"`. Documented in [HTTP API](reference/http-ingestion-api.md).

**Prevention:** Reuse `_minimal_jpeg(seed)` pattern from integration tests.

---

### Problem: Tests expected 202 but got 200

**Symptom:** `assert r.status_code == 202` failed.

**Root cause:** `JSONResponse({...})` without explicit `status_code` defaults to 200.

**Solution:** `JSONResponse(..., status_code=202)` and route decorator `status_code=202`.

---

### Problem: Idempotency unit test patched wrong module

**Symptom:** Idempotency behavior not exercised; test passed incorrectly or failed oddly.

**Root cause:** `monkeypatch` targeted wrong import path; FastAPI resolves dependencies at runtime.

**Solution:** Use FastAPI **`dependency_overrides`** on `get_app_settings`, `get_s3_client`, `get_kafka_producer`, `get_idempotency_store`, `get_jwt_claims`.

**Prevention:** Prefer `dependency_overrides` over patching for ingest tests.

---

### Problem: `get_s3_client(settings)` called directly — overrides ignored

**Symptom:** Unit tests could not mock S3 after refactor.

**Root cause:** Route handler called `get_s3_client(settings)` instead of `Depends(get_s3_client)`.

**Solution:** Inject via `Depends(get_s3_client)` and `Depends(get_kafka_producer)` in route signature.

**Prevention:** All external clients in routes should use `Depends()` for testability.

---

### Problem: Kafka mock missing `key` argument

**Symptom:** Unit test failed on `produce()` assertion.

**Root cause:** Production code passes `key=device_id.encode("utf-8")`; mock expected call without `key`.

**Solution:** Update mock to accept `key=` kwarg.

---

### Problem: Registration from another laptop needs a public or LAN URL

**Symptom:** Phone/other laptop cannot call `127.0.0.1:8000` on the Windows host.

**Root cause:** Loopback is machine-local. Quick Cloudflare tunnels expire / rate-limit (`429`) when restarted often.

**Solution:** Bind is already `0.0.0.0:8000` — use host Wi‑Fi IP on the same LAN, or `cloudflared tunnel --url http://127.0.0.1:8000` and copy the printed `trycloudflare.com` URL. Set `ADMIN_API_TOKEN` before exposing. Documented in [register identities](how-to/register-identities.md).

**Prevention:** Prefer a named Cloudflare tunnel for stable URLs; keep quick tunnels for short demos only.

---

## Stage 4 — Worker

### Problem: Integration test hung — worker never exited

**Symptom:** `test_stage4_worker_audit` blocked until pytest timeout.

**Root cause:** `consumer.poll(None)` blocks forever when no message matches; shared consumer group saw other messages; malformed smoke strings on topic counted toward `max_messages`.

**Solution:**

- `idle_timeout_s` on `run()` when `max_messages` is set.
- `request_id_filter` to process only the test’s `request_id`.
- Malformed Kafka JSON: commit and **do not** increment `processed` count.

**Prevention:** Bounded worker runs in tests always set `max_messages`, `idle_timeout_s`, and usually `request_id_filter`.

---

### Problem: Many “skipping malformed kafka message” warnings in tests

**Symptom:** Logs full of warnings; worker eventually finds real message.

**Root cause:** Leftover non-JSON or legacy smoke payloads on `frames.incoming` from earlier Stage 1/3 runs.

**Solution:** Expected behavior — worker skips and commits. Tests filter by `request_id`.

**Prevention:** Optional: use dedicated topic or `rpk topic delete` in test setup (not required today).

---

## Stage 5 — Embeddings

### Problem: Integration test matched **wrong** identity

**Symptom:** `assert identity_id == enrolled_id` failed; another UUID returned.

**Root cause:** **Deterministic embedder** — similar JPEG seeds produce similar vectors. Shared dev database accumulated enrollments from prior test runs; pgvector returned another identity above threshold.

**Solution:**

- Unique `device_id` per test run (`dev-s5-{uuid}`).
- Unique JPEG seed derived from test suffix.
- Do not reuse fixed seeds like `_minimal_jpeg(7)` across tests.

**Prevention:** Treat local DB as shared state; isolate tests with UUIDs or cleanup rows in fixtures.

---

### Problem: No ONNX / GPU in local dev

**Symptom:** Production design assumes InsightFace/ONNX; repo has no GPU pipeline yet.

**Root cause:** Stage 5 gate is “enroll + match + reject,” not “production accuracy.”

**Solution:** `DeterministicEmbedder` — SHA256-derived unit vectors, stable for CI. Same image bytes → same vector. Documented as **stub** in [stage-5](stages/stage-5-embeddings.md). For real faces set `EMBEDDING_BACKEND=insightface` after `pip install -e ".[ml]"`.

**Prevention:** Keep contracts stable (`Embedder` protocol, `EMBEDDING_MODEL_NAME`, `vector(512)`); re-enroll when switching models.

---

## Stage 6 — Temporal voting

### Problem: Cooldown integration assertion failed — expected `cooldown`, got `pending`

**Symptom:** `cooldown_count >= 1` failed after 5 frames.

**Root cause:** After first event commit, vote list is **cleared**. Frames 4–5 only added **2** new votes — not enough for `VOTE_MIN_MATCHES=3` to reach consensus again (hence `pending`, not `cooldown`).

**Solution:** Ingest/process **7** frames: 3 to commit, then 3 more to build a new window, 7th triggers `cooldown`.

**Prevention:** When testing cooldown, account for vote list reset on commit.

---

### Problem: `ResourceClosedError` in SQL assertion block

**Symptom:** Test failed after events assertion; connection closed.

**Root cause:** SQL ran **outside** `with engine.connect()` block.

**Solution:** Keep all queries inside one `with engine.connect() as conn:` context.

---

## Stage 7 — Notifications

### Problem: Duplicate notifications on worker retry

**Symptom:** Risk of multiple `notifications` rows per event if worker re-runs.

**Root cause:** At-least-once Kafka delivery.

**Solution:**

- `notification_exists_for_event()` before insert.
- Notify only when `persist_committed_event` returns `created=True` (new event).
- `stage7.notify` audit idempotency via `already_succeeded`.

**Prevention:** Always check `event_id` uniqueness in application layer (no DB unique on `event_id` alone today — app-level guard is intentional for Stage 7).

---

## Cross-cutting

### Problem: Documentation out of sync with code (Stages 3–7 “not implemented”)

**Symptom:** `design-overview.md` still said ingestion/worker/notifications were missing.

**Root cause:** Docs updated only per-stage in how-tos; overview pages lagged.

**Solution:** Full doc pass: [stages/](stages/README.md), [reference/](reference/README.md), README, CHANGELOG, design-overview.

**Prevention:** Update stage page + overview when closing each stage gate.

---

### Problem: `get_settings()` cache stale in tests

**Symptom:** `monkeypatch.setenv` had no effect on worker settings.

**Root cause:** `@lru_cache` on `get_settings()`.

**Solution:** `get_settings.cache_clear()` after env changes in integration tests (e.g. Stage 6 `VOTE_MIN_MATCHES`).

**Prevention:** Call `cache_clear()` in any test that mutates env after first `get_settings()` load.

---

### Problem: PowerShell `&&` invalid in older versions

**Symptom:** Agent/shell scripts failed with parser error on `cmd1 && cmd2`.

**Root cause:** Windows PowerShell 5.x does not support `&&`.

**Solution:** Use `;` separators or separate commands in docs and CI snippets.

---

## Hardening pass (post Stage 8) — bugs found in review and fixes

Cross-cutting review of ingest, worker, embeddings, voting, and registration (2026-12). Real push/SMS notification channels remain **deferred**.

### Bug: InsightFace enroll vs worker `model_name` mismatch

**Symptom:** Register succeeded with InsightFace but ingest returned `matched: false` / `unknown` even for the same person when `EMBEDDING_MODEL_NAME` was left as `deterministic-v1`.

**Root cause:** HTTP register stored `embedder.model_name` (rewritten to `insightface-buffalo_l`). Worker searched with raw `settings.embedding_model_name`.

**Fix:** Worker search/audit and CLI enroll always use `embedder.model_name`.

### Bug: Notification skipped when event already existed

**Symptom:** Race or retry after event insert could leave an `events` row with **no** `notifications` row.

**Root cause:** `_dispatch_notification` ran only when `persist_committed_event` returned `created=True`.

**Fix:** Always attempt notify on commit (persist is idempotent on `event_id`). Skip-path heals missing notify when voting already succeeded.

### Bug: Concurrent event insert raised `IntegrityError`

**Symptom:** Two workers committing the same `request_id` could crash the consumer.

**Fix:** Insert under a SAVEPOINT; on unique violation re-select existing row and continue (`created=False`).

### Bug: Stage 5 re-embedded on every Kafka retry

**Symptom:** Redelivery re-ran InsightFace and duplicated `stage5.match` audits.

**Fix:** If match already succeeded, rebuild `MatchResult` from audit (or raise `no_face`) and skip embed.

### Bug: Open `/tools/register` on public tunnels

**Symptom:** Webcam enroll UI had no admin token; anyone with the URL could enroll.

**Fix:** `TOOLS_REGISTER_ENABLED` (auto: on when `AUTH_MODE=disabled`, off when `required`). Explicit `false` for shared tunnels.

### Bug: Unauthenticated match result + unbound JWT device

**Symptom:** `GET /ingest/result/{id}` leaked names without auth; JWT did not constrain `device_id`.

**Fix:** Result endpoint uses the same JWT gate as ingest. If the token has a `device_id` claim, it must match the form field.

### Bug: Idempotency key lost before first Redis write

**Symptom:** Crash after lock but before storing the key minted a new `request_id` on retry.

**Fix:** Provisional incomplete Redis put (same `request_id` / `s3_key`) before JPEG validation.

### Bug: Sync `wait_seconds` blocked the event loop path

**Fix:** Async wait with `asyncio.sleep` + `asyncio.to_thread` for DB polls. Prefer poll via `GET /ingest/result` under load.

### Bug: DB session held during InsightFace

**Fix:** Embed outside `session_scope` in worker and register/enroll HTTP paths; pass `vector=` into upsert.

### Bug: Duplicate identities for the same display name

**Fix:** `POST /identities/register` reuses the active identity with that name (`created` flag in response). Since migration `20261218_0004` it does so only if the face fits too, and adds the photo instead of replacing it; otherwise it answers `409`.

### Perf / known limits (documented, not fully “fixed”)

| Item | Status |
| ---- | ------ |
| No HNSW/IVFFlat on embeddings | Exact cosine search; OK for small galleries |
| Kafka sync commit per message | Intentional at-least-once |
| Real FCM/SMS/webhook notify | Deferred (log stub only) |
| CSRF on tools register | Mitigated by tools gate + private URL expectation |

### CI: Stage 4 test hardcoded Postgres `:5432`

**Symptom:** Integration failed with connection refused after Compose mapped host **5433**.

**Fix:** Test uses `get_settings().database_url`.

---

## Summary table

| Stage | Problem (short) | Fix (short) |
| ----- | ----------------- | ----------- |
| 0 | Late config failures | `config_check`, `AppSettings` |
| 1 | Kafka verify hang | Partition-aware consume |
| 1 | MinIO mc grep | Shell `read` compare |
| 1 | DB connection timeout | Start Docker Compose |
| 1 | Host PG vs Compose port | Host **5433** in Compose / `.env.example` |
| 2 | Enum `SUCCEEDED` vs `succeeded` | `_pg_enum()` |
| 3 | Invalid test JPEG | SOI + EOI markers |
| 3 | HTTP 200 vs 202 | Explicit status on response |
| 3 | Idempotency test | `dependency_overrides` |
| 3 | S3 mock bypass | `Depends(get_s3_client)` |
| 3 | Idempotency pre-put gap | Early incomplete Redis put |
| 3 | `wait_seconds` blocks | Async wait + prefer result poll |
| 3 | Open tools register | `TOOLS_REGISTER_ENABLED` |
| 3 | Result/JWT device | Auth on result; bind `device_id` claim |
| 4 | Worker test hang | `idle_timeout_s`, `request_id_filter` |
| 4 | Stage4 CI port 5432 | Use `DATABASE_URL` |
| 5 | Wrong identity match | Unique device/JPEG per test |
| 5 | No real ML model | Deterministic embedder stub |
| 5 | model_name mismatch | Always `embedder.model_name` |
| 5 | Re-embed on retry | Idempotent stage5 from audit |
| 5 | Embed holds DB conn | Embed outside session |
| 5 | Duplicate display names | Reuse active identity on register |
| 6 | Cooldown test logic | 7 frames, not 5 |
| 6 | SQL connection closed | Single `connect()` block |
| 7 | Duplicate notifications | Idempotent notify |
| 7 | Notify skipped if `created=False` | Always attempt + heal skip-path |
| 7 | Event insert race | SAVEPOINT + reselect |
| * | Stale docs | Stage + reference doc pass |
| * | Cached settings in tests | `get_settings.cache_clear()` |

---

## Contributing new entries

When you hit a non-obvious issue:

1. Note **stage**, **symptom**, **root cause**, **fix** (with file paths).
2. Add a row to the summary table.
3. Link from [troubleshooting](troubleshooting.md) if it is a common operator issue.
