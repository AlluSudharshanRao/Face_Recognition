# Troubleshooting

Common issues when running the local pipeline (Stages 0–8).

For **why** these issues appeared during implementation and permanent fixes in code, see [Problems and solutions](problems-and-solutions.md).

## Docker / infrastructure

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `connection timeout` to Postgres | `docker compose ps` | `docker compose -f infra/docker-compose.yml up -d` |
| `verify-stage1.ps1` fails Kafka | Redpanda healthy? | `docker compose logs redpanda`; re-run script |
| MinIO 403 | Wrong keys in `.env` | Match `minioadmin` defaults in `.env.example` |

## Ingestion / registration (Stage 3 + 5)

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `415` on upload | JPEG has `FF D8` … `FF D9` | Use valid JPEG; see [HTTP API](reference/http-ingestion-api.md) |
| `502` s3/kafka | Stack up? | Verify Stage 1; check `S3_ENDPOINT`, `KAFKA_BROKERS` |
| `403` "host name is not trusted" or "other websites" on our own page | Opened through a tunnel, domain or proxy | Add the host name to `TRUSTED_HOSTS` and restart |
| `503` on `/healthz` | `checks` names what is down | Start it; the reason is in the `fr_ingest` log |
| `"status":"degraded"` on `/healthz` | Is the worker running? | Start it; photos wait meanwhile |
| `401` on `/ingest/frame` | `AUTH_MODE=required` | Set `AUTH_MODE=disabled` locally or provide JWT |
| `401` on `/identities*` | Wrong/missing token | Send `X-Admin-Token` matching `ADMIN_API_TOKEN` in `.env` |
| `429` "too many requests" | Who sends so much? The `fr_ingest` log names the `sender` once a minute | Wait for `Retry-After`. If it is your own cameras, raise the [limit](configuration.md#request-limits); behind a proxy on another machine, set `FORWARDED_ALLOW_IPS` |
| `APP_ENV=prod refuses to start` | The message lists every unsafe setting | Change them: [settings for production](configuration.md#settings-for-production) |
| `422` register / no face | InsightFace backend | Use a clear face photo, or stub backend for byte-identical tests |
| Other device cannot reach `:8000` | Firewall / wrong IP | Use Wi‑Fi IPv4; allow TCP 8000; or use Cloudflare Tunnel — [register how-to](how-to/register-identities.md) |
| Tunnel `429` / expired URL | Quick tunnel churn | Wait and restart `cloudflared`; copy the new `trycloudflare.com` URL |
| Postgres auth fail on `5432` | Host Postgres vs Compose | Use host port **5433** (`DATABASE_URL` in `.env.example`) |
| `502` `EndpointConnectionError` (S3) | MinIO stopped | `docker compose -f infra/docker-compose.yml up -d` |
| `415` on `/ingest/video` | OpenCV / corrupt clip | `pip install -e ".[ml]"`; use a short mp4/mov |
| Visit stuck `pending` | No finalize | Send `visit_end=true`, or wait `VISIT_IDLE_TIMEOUT_SECONDS`; check that the worker is running |
| `422` `visit_end requires visit_id` | Form fields | Always pair `visit_end` with `visit_id` |

## Production installation

| Symptom | Check | Fix |
| ------- | ----- | --- |
| `run setup.sh first` | Is there an `.env` in `infra/production`? | `./setup.sh`, see [run in production](how-to/run-in-production.md#install) |
| "password authentication failed" after a new setup | Old data from an earlier setup is still there | Put back the old `.env`. The passwords belong to the data |
| `bind source path does not exist: …/removed` | `BACKUP_DIR` was changed | Move the whole old folder there, including `removed` |
| Camera reports an untrusted certificate | Does it have `tls/ca.crt`? Is the address it uses in the certificate? | [Add the address](how-to/run-in-production.md#keep-it-running) |
| `backup` logs "backup failed" | The reason is in the same line or above | It tries again every 15 minutes |
| Restoring says "the database is in use" | | `docker compose stop api worker` |

## Worker (Stages 4–7)

| Symptom | Check | Fix |
| ------- | ----- | --- |
| Photos accepted, but results stay `pending` | Is the worker running? | Start it; waiting photos are then processed. After a crash, another worker takes over within about 10 seconds |
| Worker idle, no messages | Topic has data? | Ingest a frame first; check `WORKER_AUTO_OFFSET_RESET=earliest` |
| `invalid input value for enum` | Old code / ORM | Ensure `_pg_enum()` in `models.py`; restart worker |
| Match wrong identity | Stale enrollments in DB | Use unique test JPEGs; clean test rows |
| No `events` row | Not enough votes | Ingest `VOTE_MIN_MATCHES` frames; check `stage6.voting` audit |
| No visit `events` with `visit_id` | Looking at wrong API | Poll `GET /ingest/visit/{visit_id}` (not only per-frame result) |
| `vote_result: cooldown` | Expected after first event | Wait `EVENT_COOLDOWN_SECONDS` or use new device id in tests |
| Log: `things and animals are not looked for: … is missing` | Is the model file there? | `python -m fr_ops model` downloads it (34 MB); or set `OBJECT_DETECTION=off` to look for faces only |
| No animals or things in results, and no such warning | `OBJECT_DETECTION`; is the kind set to **Ignore**? | `auto` uses YOLOX-s only with the real face model. Check *Settings → Animals and things* on the dashboard |
| A parked car, a bench or a plant is named in every visit | Always in view of that camera | *Settings → Animals and things*: open its category's *Kinds* and tick **Ignore** for it |
| A camera without visits does not report a dog it sees | Seen in `OBJECT_MIN_FRAMES` photos within `VOTE_WINDOW_SECONDS`? Already reported in the last `OBJECT_QUIET_SECONDS`? | Expected: a kind is reported once while it stays. See [Things and animals](how-to/things-and-animals.md#what-is-kept) |
| A visit with only an animal is not on *Unknown visitors* | Its status is `no_face` | Expected: it is in Activity. Filter by *Animals and things* to find it |

## Tests

| Symptom | Fix |
| ------- | --- |
| Integration skipped | Set `DATABASE_URL` in env; start Docker |
| `(FAIL_ON_SKIP=1)` in CI | A test was skipped, for example because a package is missing. Install what it needs |
| Many `no_face` failures locally | `.env` uses the real face model. Set `EMBEDDING_BACKEND=deterministic EMBEDDING_MODEL_NAME=deterministic-v1 MATCH_MIN_SIMILARITY=0.92` for the test run, and stop the worker |
| Kafka consumer hang (old) | Use `WORKER_MAX_MESSAGES` + `request_id_filter` in tests |
| Test visits or people appear on your own dashboard after an integration test run | The tests and your running worker used the same topic and database. Stop the worker first, or give the tests their own: `DATABASE_URL=…/fr_scratch_tests` (an empty database, migrated), `KAFKA_TOPIC_FRAMES_INCOMING=scratch.in`, `KAFKA_TOPIC_FRAMES_FAILED=scratch.failed`. Then delete the test data from your database |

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
