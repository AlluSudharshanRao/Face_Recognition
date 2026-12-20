# Problems faced and solutions (by stage)

This document records **real issues** encountered while building Stages 0–8 locally, and in the reviews after that: symptoms, root causes, fixes, and how to avoid recurrence. It complements [Troubleshooting](troubleshooting.md) (quick lookup) with **implementation history**.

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
| CSRF on tools register | Fixed later: [number 10](#10-other-websites-could-register-faces) of the next review |

### CI: Stage 4 test hardcoded Postgres `:5432`

**Symptom:** Integration failed with connection refused after Compose mapped host **5433**.

**Fix:** Test uses `get_settings().database_url`.

---

## Review of December 2026 — missed visitors, face data and reliability

A file-by-file review of the finished pipeline found 19 problems. Most made visitors go missing or get the wrong name **without any error**. The numbers are those of the review. All are fixed, except that number 9 is only fixed in part. Tests are named where they guard the fix.

### Visitors missed or misreported

#### 1. One bad upload stopped all recognition

**Symptom:** After a frame with a 120-character `visit_id`, or a tiny JPEG claiming to be 65000×65000 pixels, the worker exited. After a restart it read the same message and exited again.

**Root cause:** Any processing error ended the worker before the Kafka offset was committed. There was no difference between an outage, which passes, and a frame that can never be processed.

**Fix:** The API refuses over-long fields (`422`) and JPEGs above 100 megapixels (`415`). The worker retries outages for `WORKER_RETRY_SECONDS`, and copies a frame that can never work to `frames.failed` and moves on (`src/fr_worker/errors.py`, `worker.py`).

**Tests:** `test_bad_frame_is_set_aside_and_next_frame_processed`, `test_worker_skips_a_bad_frame_and_processes_the_next`.

#### 3. Visits disappeared or got somebody else's result

**Symptom:** A visit without `visit_end` never led to an event. A visit whose database commit failed was skipped on retry. A reused `visit_id`, even from another camera, returned the old result: a stranger was reported as "Alice".

**Root cause:** An open visit only lived in Redis and expired there. It was marked as finished *before* the commit. Its Redis key was the `visit_id` alone.

**Fix:** Quiet visits are closed after `VISIT_IDLE_TIMEOUT_SECONDS`. A visit is marked as finished only after the commit. Visits are kept per device, and their event is named after their first frame (`src/fr_core/visit/aggregate.py`).

**Tests:** `test_quiet_visit_is_closed_once`, `test_failed_commit_does_not_lose_the_visit`, `test_same_visit_id_on_two_devices_stays_separate`.

#### 4. Only the largest face counted

**Symptom:** A registered person standing behind a stranger led to an "unknown" event.

**Root cause:** All faces were matched, but only the largest one took part in voting.

**Fix:** Every face votes, and each person gets an event of their own (`src/fr_core/voting/engine.py`).

**Tests:** `test_person_behind_a_stranger_is_recognised`, `test_group_photo_reports_each_person_once`.

#### 5. All strangers counted as one person

**Symptom:** A second stranger within 60 seconds was not reported.

**Root cause:** Votes and cooldown used one shared key for everybody unknown.

**Fix:** Strangers are told apart by their faces. Faces too unclear to compare are counted apart from them.

**Tests:** `test_unclear_faces_are_counted_apart_from_strangers`, `test_everyone_in_a_group_is_found_and_told_apart`.

#### 6. One matching frame named a whole visit

**Symptom:** Nine frames of a stranger and one that happened to match Alice were recorded as a visit by Alice.

**Root cause:** The best match of any frame became the name of the visit.

**Fix:** A name needs `VISIT_MIN_MATCHES` frames. Weaker matches are listed in `possible_identities`.

**Tests:** `test_one_match_does_not_name_a_visit`, `test_visit_is_not_named_after_one_frame`.

#### 7. Only the first 15 seconds of a video were checked

**Symptom:** Somebody who appeared later in a clip was missed, without a warning.

**Root cause:** Sampling ran at 2 frames a second and stopped at 30 frames.

**Fix:** The samples are spread over the whole clip. Damaged clips get a `warning` (`src/fr_ingest/video.py`).

**Tests:** `test_long_clip_is_covered_to_the_end`, `test_video_that_stops_early_is_reported`.

### Registration

#### Registration answered 500 after saving the person

**Symptom:** The person was stored, but the page showed an error.

**Root cause:** The success log passed a field called `created`, a name that Python's logging reserves.

**Fix:** The field has another name.

**Test:** `test_register_succeeds_with_info_logging`.

#### 8. Registering an existing name replaced that person's face

**Symptom:** Two people called Alex could not both be registered; the second took over the first one's entry.

**Root cause:** Registration looked people up by name and overwrote their one photo.

**Fix:** The face has to fit the name. Otherwise the answer is `409` with a `code`, and `separate_person` registers somebody new (`src/fr_core/embeddings/registration.py`).

**Tests:** `test_same_name_never_replaces_another_persons_face`, `test_two_registrations_at_once_do_not_both_take_the_name`.

#### 9. Photos can fool it, and one reference photo per person (fixed in part)

**Symptom:** A poor reference photo made somebody hard to recognise. A printed photo of a registered person is recognised as that person.

**Root cause:** The quality score was stored but never used to judge a photo, there was room for one photo per person, and there is no liveness check.

**Fix:** Up to `IDENTITY_MAX_PHOTOS` photos per person (migration `20261218_0004`), and unsuitable ones are refused with the reason (`src/fr_core/embeddings/quality.py`).

**Still open:** There is no liveness check, so **a match must not unlock anything**. See [Liveness detection](future/liveness-detection.md).

**Tests:** `test_poor_reference_photos_are_refused`, `test_photos_survive_downgrade_and_upgrade`.

### Security and privacy

#### 2. Database, photos and queue were open to the network

**Symptom:** Other computers on the same network could have reached them.

**Root cause:** Compose published all ports on every network interface, with default passwords and none for Redis.

**Fix:** All ports are published on `127.0.0.1` (`infra/docker-compose.yml`). This is checked by `tests/unit/test_compose_ports.py`.

#### 10. Other websites could register faces

**Symptom:** A page open in a browser on the same computer could send a registration to the app.

**Root cause:** Without sign-in, nothing checked where a request came from.

**Fix:** Requests from other websites get `403`, and pages without sign-in only work under local names and `TRUSTED_HOSTS` (`src/fr_ingest/guard.py`). Cameras and `curl` are not affected.

**Tests:** `test_other_websites_cannot_send_anything`, `test_a_foreign_domain_pointed_at_this_machine_gets_nothing`.

#### 11. Face data was never deleted

**Symptom:** Photos were kept forever, and a removed person's face data stayed in the database.

**Root cause:** The bucket had no expiry, and removing somebody only changed their status.

**Fix:** Photos expire after `FRAME_RETENTION_DAYS`. `DELETE /identities/{id}` deletes the face data, and `?erase=true` also the photos and the name in the history (`src/fr_core/retention.py`, `src/fr_core/embeddings/erasure.py`). Migration `20261218_0005` deletes the face data of people removed earlier; this cannot be undone.

**Not covered:** log files, backups, old MLflow runs, and photos in which the person was not recognised (those expire).

**Tests:** `test_erasing_a_person_removes_every_trace`, `test_photo_expiry_is_set_in_the_object_store`.

#### 12. Any signed-in device could read another device's results

**Root cause:** The `device_id` in a token was only checked for uploads.

**Fix:** Such a token only sees its own device; other results look pending. A token *without* `device_id` still sees everything.

**Test:** `test_signed_in_devices_cannot_read_each_others_results`.

### Reliability and monitoring

| # | Symptom | Root cause | Fix | Guarded by |
| - | ------- | ---------- | --- | ---------- |
| 13 | Notification logs did not say who or where | The log formatter only wrote five known fields | All extra fields are written | `test_notification_log_says_who_and_where` |
| 14 | A slow upload froze the whole API | Storing, queueing and video decoding ran in the event loop | They run in threads of their own | `test_a_stuck_upload_does_not_stop_the_api` |
| 15 | A huge video filled the memory before it was refused | The size was checked after reading the file | Refused with `413` from the announced size, or while it arrives | `test_large_bodies_are_refused_before_they_are_read` |
| 16 | Metrics grew with every result ID | The full path was used as a label | The route is used, and at most 100 devices | `test_metrics_do_not_grow_with_ids` |
| 17 | `/healthz` always said "ok" | It checked nothing | It checks database, Redis, queue and storage; `503` names what is down | `test_health_names_what_is_down` |
| 18 | No event ever, with settings such as more votes than the window holds | Settings were not checked against each other | Refused at startup with the reason | `test_settings_that_cannot_work_are_refused` |
| 19 | `500` for a non-English character in the admin token | The token was compared as text, which only works for ASCII | Compared as bytes | `test_admin_token_with_any_characters` |

### Problems in the fixes themselves

Independent reviews and repeated testing found these before they were released:

| Problem | Root cause | Fix |
| ------- | ---------- | --- |
| The first photo after a pause took up to 20 seconds | Redpanda advertised `localhost`, which can mean IPv6, where nothing listened after ports were limited to `127.0.0.1` | It advertises `127.0.0.1`; `.env` needs `KAFKA_BROKERS=127.0.0.1:19092` |
| An erased name came back | The worker, or a second erasure, saved a result it had read before | Postgres locks make them wait for each other (`src/fr_core/db/locks.py`) |
| A photo added during a deletion survived it | Adding and deleting did not wait for each other | Both take the registration lock |
| Erasing one person could erase somebody else's whole visit | A weak, merely *possible* match counted as that person's visit | Only that person's own faces are removed from such a visit |
| People removed before the update kept their face data | Only new deletions were covered | Migration `20261218_0005` |
| Our own page was refused behind a proxy | The proxy changed the `Host` header | `TRUSTED_HOSTS` is also compared with the `Origin` |
| Many health checks could hold up uploads | They all waited for one check that hung | Callers get the previous result meanwhile |

### Tests that passed for the wrong reason

#### Unit tests passed locally and failed in CI

**Symptom:** Five unit tests failed on GitHub with missing settings.

**Root cause:** Locally they read the developer's `.env`. CI has none.

**Fix:** Unit tests ignore `.env` and the settings of the shell (`tests/unit/conftest.py`).

**Prevention:** Try CI problems in a copy made with `git archive`, which has no `.env`.

#### A new worker test stopped all unit tests on Windows

**Symptom:** The unit job on GitHub failed before it ran a single test: `module 'signal' has no attribute 'SIGKILL'`. The integration job was skipped because of that.

**Root cause:** The unit job runs on Windows, which has no `SIGKILL`. pytest loads every test file before it selects the unit tests, so one integration test was enough.

**Fix:** The test looks the signal up by name when it runs, and is skipped on Windows (`tests/integration/test_failure_recovery.py`).

**Prevention:** No code at the top level of a test file, including `parametrize`, may need a certain operating system.

#### Some tests never ran in CI, or proved nothing

- Three database tests were skipped in CI, because they looked for `DATABASE_URL` in the shell, and CI only has it in `.env`. They now use the settings.
- 27 tests, among them all with the real face model and nearly all for video, were skipped in CI, because it did not install the packages they need. It does now, and with `FAIL_ON_SKIP=1` a skipped test counts as failed.
- Two monitoring tests had no `unit` or `integration` marker, so CI never selected them. A test without a marker is now an error (`tests/conftest.py`).
- The failure drills passed when the worker crashed, and never checked that it recovered. Now they do (`src/fr_e2e/drills.py`).

### Found while the app was running

#### The worker stopped after the computer slept

**Symptom:** A laptop slept for 15 minutes with its lid closed. The worker then ended with `_MAX_POLL_EXCEEDED`, and nobody was recognised until it was started again. No photo was lost.

**Root cause:** While asleep, the worker misses its deadlines, and Kafka gives its cameras away. The Kafka client reports this once and rejoins by itself, but the worker treated every report as fatal. The same would have happened after finishing a frame that was no longer its own, with `UNKNOWN_MEMBER_ID`.

**Fix:** After temporary queue problems the worker logs a warning and goes on (`is_temporary_queue_error` in `src/fr_worker/errors.py`). A frame that is read twice for this reason is counted once. Lasting problems, such as a missing topic, still end the worker.

**Tests:** `test_worker_goes_on_after_being_frozen` freezes a real worker at both moments. `test_lasting_queue_problems_stop_the_worker` covers the rest.

### Found by comparing with industry standards

#### Production mode started with unsafe settings

**Symptom:** With `APP_ENV=prod` the app started with sign-in switched off, with the admin token and passwords that are published in this repository, or with the stand-in face model that recognises nobody. The tunnel guide used the published token as well.

**Root cause:** `APP_ENV` was read but never used.

**Fix:** With `APP_ENV=prod` such a start is refused, with a list of everything to change ([settings for production](configuration.md#settings-for-production), `production_problems` in `src/fr_core/settings.py`). Everywhere else the API warns when other devices can reach it with such settings.

**Tests:** `test_unsafe_settings_are_refused_in_production_only`, `test_the_example_settings_are_refused_in_production`.

#### A refused start wrote passwords to the log

**Symptom:** When a setting was wrong, the error message could end with the admin token or a password.

**Root cause:** pydantic adds the first and last of the values it was given to its errors.

**Fix:** `hide_input_in_errors` in `src/fr_core/settings.py`. If such an error was ever shared or stored, change the password it shows.

**Test:** `test_a_refused_start_does_not_print_secrets`.

#### Nothing stopped a flood, or guessing the admin token

**Symptom:** One sender could keep the API and the worker busy for everybody, and try any number of admin tokens.

**Root cause:** There were no limits on how often somebody may ask.

**Fix:** Limits per address, per device and for wrong admin tokens ([request limits](configuration.md#request-limits), `src/fr_ingest/limits.py`). Three details matter:

- A device's limit includes the address. Otherwise anybody could block a camera by sending photos under its name.
- After too many wrong tokens the right one is refused as well. Otherwise guessing could simply go on.
- The limits do not use Redis, so they also work while it is down.

**Tests:** `test_a_camera_keeps_working_during_a_flood` floods a real API; `tests/unit/test_limits.py` covers the rest.

#### An update elsewhere could break the app

**Symptom:** None yet. Every install took the newest version of every package, so the same code could work today and fail tomorrow.

**Fix:** `constraints.txt` names the exact versions the tests ran with. CI installs those, and checks them for known security problems every week.

### Found while preparing real operation

All of this is solved by the [installation for production](how-to/run-in-production.md) and tested by `tests/production/test_production.py`, which breaks a real copy of it.

#### A broken disk would have lost everybody

**Symptom:** There was one copy of the registered people and the history.

**Fix:** An encrypted backup every day (`src/fr_ops/backup.py`). It only counts after it was restored into a separate database with the same number of rows in every table.

**Test:** `test_backup_and_restore_after_losing_everything` deletes the database and the photos, then brings everybody back.

#### Restoring a backup would have brought back erased people

**Symptom:** None yet. Somebody who was erased on Tuesday is still in Monday's backup.

**Fix:** Every removal is also written to a list outside the database, with a number instead of the name (`src/fr_core/embeddings/ledger.py`). Restoring repeats those removals before the restored database is used, and refuses to run without the list.

#### A backup of nothing replaced the good one

**Symptom:** Found by testing. After the database was lost, the new and empty one was backed up as well. `restore latest` would then have restored an empty database.

**Fix:** An empty database is not backed up while older backups exist. The message says to restore one first.

#### The copies for an emergency were not enough

**Symptom:** Found by going through the recovery steps. The guide asks people to keep `.env`, `secrets` and `backups`, but the certificate that cameras trust was only in `tls`. On a new computer, every camera would have needed a new one.

**Fix:** It is in `secrets` too, and `certificate` creates everything else that is missing.

**Test:** `test_the_copies_people_keep_are_enough_for_a_new_computer`.

#### Nothing started again, and nobody was told

**Symptom:** After a crash or a restart of the computer, everything stayed off. `/healthz` said `ok` while no worker was running.

**Root cause:** No restart rules. The worker was left out of the health check on purpose, and nothing looked at the measurements it offered instead.

**Fix:** Docker restarts every part. The worker shows a sign of life every 10 seconds from the loop that does the work (`src/fr_core/heartbeat.py`): without it `/healthz` says `degraded` and an alert goes out, and a worker stuck for 5 minutes ends itself. Alertmanager waits 5 minutes by default before it reports that a problem is solved; here it is 1 minute.

#### The queue could be used without a password

**Symptom:** Anybody who reached the queue could read and add photos. Switching on its sign-in was not enough: two web services in the same program (ports 8081 and 8082) still answered without a password.

**Fix:** Sign-in with `KAFKA_USERNAME` and `KAFKA_PASSWORD`, and a settings file for Redpanda that leaves both services out (`infra/production/redpanda/redpanda.yaml`).

**Test:** `test_the_parts_ask_each_other_for_a_password`.

#### A power cut could lose photos that were confirmed

**Symptom:** None yet. Redpanda's mode for development confirms a message before it is on the disk.

**Fix:** The installation for production runs without that mode and with `write_caching_default: "false"`. The local one still uses it, because it is faster.

#### The setup script would not run after a checkout on Windows

**Symptom:** None yet. Git on Windows would have given `setup.sh` Windows line endings, which the shell in WSL does not understand.

**Fix:** `.gitattributes` keeps Unix line endings for `*.sh` and `Dockerfile`.

### Found by the load test

Stopping a worker held up recognition for about 45 seconds. The problem, its cause, the fix and the measurements are in the [load test report](../loadtest/REPORT.md#problem-found-and-fixed-recognition-stopped-for-45-seconds-when-a-worker-stopped).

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
| 1 | Services open to the network | Ports on `127.0.0.1` only |
| 3 | 500 after registering | No reserved name in the log fields |
| 3 | Name took over another person's face | Face must fit the name, else `409` |
| 3 | Only 15 s of a video checked | Samples spread over the whole clip |
| 3 | Other websites could register faces | `guard.py`, `TRUSTED_HOSTS` |
| 3 | Result readable by other devices | `device_id` claim checked on reading |
| 3 | Upload froze the API | Upload threads |
| 3 | Health check always ok | Checks all four services |
| 4 | Bad frame stopped the worker | `frames.failed`, retry of outages only |
| 4 | 45 s without results after a worker stopped | Leaves the group on SIGTERM; session 10 s |
| 4 | Worker stopped after the computer slept | Goes on after temporary queue problems |
| 5 | Face data never deleted | Expiry, `DELETE`, `?erase=true` |
| 6 | Only the largest face voted | Every face votes |
| 6 | Strangers counted as one | Told apart by their faces |
| 6 | Visits lost, mixed up or misnamed | Idle timeout, per device, `VISIT_MIN_MATCHES` |
| * | Unit tests read the local `.env` | `tests/unit/conftest.py` |
| 0 | Unsafe settings accepted in production | `APP_ENV=prod` refuses them |
| 0 | Passwords in the error of a refused start | `hide_input_in_errors` |
| 3 | Floods and guessed admin tokens | `limits.py`, `429` |
| * | 27 tests skipped in CI | Packages and model installed, `FAIL_ON_SKIP` |
| * | Package versions not fixed | `constraints.txt` |
| * | No backups | Daily, encrypted, proven by restoring (`fr_ops`) |
| * | Erased people would return with a backup | List of removals, repeated when restoring |
| * | Nothing restarted, nobody was told | Restart rules, sign of life, alerts |
| 1 | Queue without a password | SCRAM sign-in, side entrances left out |
| 1 | Confirmed photos lost in a power cut | No development mode in production |
| * | `SIGKILL` in a test broke CI on Windows | Looked up by name, skipped there |

---

## Contributing new entries

When you hit a non-obvious issue:

1. Note **stage**, **symptom**, **root cause**, **fix** (with file paths).
2. Add a row to the summary table.
3. Link from [troubleshooting](troubleshooting.md) if it is a common operator issue.
