# Configuration reference

Runtime configuration is loaded from the process environment and optional local files `.env` / `.env.local` (see `AppSettings` in `src/fr_core/settings.py`). Values are validated at startup; missing required fields, and combinations that could never work (such as `VOTE_MIN_MATCHES` above `VOTE_WINDOW_SIZE`), cause an immediate error.

Related: [Technical reference](reference/README.md) (HTTP API, Kafka, Redis keys) · [Stage reference](stages/README.md)

`DATABASE_URL` is also read by the Stage 2 Alembic environment via `DatabaseSettings`, so migrations can run without requiring every non-database variable to be set.

## Environment variables

| Variable | Required | Default | Description |
| -------- | -------- | ------- | ----------- |
| `APP_ENV` | No | `local` | `local`, `staging` or `prod`. Only `prod` refuses [unsafe settings](#settings-for-production). |
| `DATABASE_URL` | Yes | - | SQLAlchemy-style URL for PostgreSQL (for example `postgresql+psycopg://user:pass@host:5432/db`). |
| `REDIS_URL` | Yes | - | Redis connection URL (for example `redis://localhost:6379/0`). |
| `KAFKA_BROKERS` | Yes | - | Comma-separated or single broker list (for example `127.0.0.1:19092`). Format may be refined when the producer client is added. |
| `KAFKA_USERNAME`, `KAFKA_PASSWORD` | No | - | Sign-in for the queue (SCRAM-SHA-256). Only together. |
| `KAFKA_TLS` | No | `false` | Encrypt the connection to the queue. |
| `KAFKA_TOPIC_FRAMES_INCOMING` | No | `frames.incoming` | Topic name for validated frame jobs. |
| `S3_ENDPOINT` | Yes | - | S3-compatible API endpoint (MinIO locally, for example `http://localhost:9000`). |
| `S3_ACCESS_KEY` | Yes | - | S3 access key id. |
| `S3_SECRET_KEY` | Yes | - | S3 secret key. |
| `S3_BUCKET_RAW` | Yes | - | Bucket for raw uploaded frames. |
| `S3_BUCKET_CROPS` | Yes | - | Bucket for face crops. |
| `S3_BUCKET_EVENTS` | Yes | - | Bucket for event thumbnails / assets. |
| `S3_BUCKET_MODELS` | Yes | - | Bucket for model artifacts. |
| `AUTH_MODE` | No | `required` | `required`: JWT public key must be set for `/ingest/frame`. `disabled`: local-only shortcut (no JWT on ingest). |
| `JWT_PUBLIC_KEY_PEM` | When `AUTH_MODE=required` | - | PEM-encoded public key for RS256 verification (multiline or `\n` escapes). |
| `JWT_AUDIENCE` | No | - | Optional expected JWT `aud` claim for ingestion. |
| `JWT_ISSUER` | No | - | Optional expected JWT `iss` claim for ingestion. |
| `ADMIN_API_TOKEN` | Recommended when exposing ingest | - | Shared secret for `/identities*` registration APIs (`X-Admin-Token` or Bearer); counts as a dashboard administrator called "access key". People use [dashboard accounts](how-to/use-the-dashboard.md#sign-in) instead. Set before Cloudflare Tunnel / LAN exposure. |
| `DASHBOARD_ENABLED` | No | `true` | The page [`/dashboard`](how-to/use-the-dashboard.md). Everything on it needs an account, or `ADMIN_API_TOKEN`. |
| `LIVE_VIEW_PICTURES_PER_SECOND` | No | `3` | Pictures a second the [live view](how-to/use-the-dashboard.md#live-view) may have recognised, for all browsers on it together: each gets its share, and is told when to send its next picture. The face model runs in the API for them, beside the workers: before this limit, five live views made the cameras 14 s late. |
| `LIVE_VIEW_CAMERA_DELAY_SECONDS` | No | `2` | When the cameras' photos wait in the queue longer than this, the live view pauses ("Paused while the cameras catch up") until they are on time. The workers show how long their photos waited, in Redis, once a second. |
| `TOOLS_REGISTER_ENABLED` | No | auto | Webcam UI `/tools/register`. `true`/`false`, or unset = **on** when `AUTH_MODE=disabled`, **off** when `required`. |
| `TRUSTED_HOSTS` | No | - | Comma-separated host names, such as a tunnel's, under which browsers may use pages and APIs that need no sign-in. `localhost`, local machine names and IP addresses always may. Plain names only: no scheme, port or wildcard. |
| `AUDIT_RETENTION_DAYS` | No | `30` | Rows of the [audit log](#worker-audit-stages) are deleted after this many days, by the worker once an hour, a few seconds at a time. Never before the photos they lead to: at least `FRAME_RETENTION_DAYS` + 1, and kept for ever while photos are (`FRAME_RETENTION_DAYS=0`), because erasing a person finds their photos through it. `0` keeps them. |
| `UNKNOWN_RETENTION_DAYS` | No | `0` | Visits where nobody was recognised are deleted after this many days, with their photos and face data, by the worker once an hour, in a thread of its own beside the cameras' photos (20 s at a time, again 10 s later while there are more); `0` keeps them. Can be changed on the dashboard's Settings page, which then wins. |
| `FRAME_RETENTION_DAYS` | No | `30` | Camera photos are deleted from object storage after this many days; `0` keeps them forever. Applied when the worker starts. Can be changed on the dashboard's Settings page, which then wins. |
| `ERASURE_LEDGER_FILE` | No | - | Who was removed is also written here, so that [restoring a backup](how-to/run-in-production.md#bring-one-back) does not bring them back. Numbers only, no names. |
| `INGEST_TLS_CERT_FILE`, `INGEST_TLS_KEY_FILE` | No | - | Certificate and key; the API then only answers with HTTPS. Only together. |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity for application code. |
| `INGEST_MAX_UPLOAD_BYTES` | No | `5242880` | Max allowed JPEG upload size (bytes). |
| `INGEST_IDEMPOTENCY_TTL_SECONDS` | No | `86400` | Redis cache TTL for `Idempotency-Key` replays. |
| `RATE_LIMIT_REQUESTS` | No | `1200` | Requests per minute from one network address, except `/healthz` and `/metrics`. `0` = no limit, also for the next two. See [Request limits](#request-limits). |
| `RATE_LIMIT_PHOTOS` | No | `300` | Photos per minute from one device. A video counts as the photos sampled from it. |
| `RATE_LIMIT_ADMIN_FAILURES` | No | `10` | Wrong admin tokens per minute from one network address. |
| `EMBEDDING_BACKEND` | No | `deterministic` | `deterministic` (stub) or `insightface` (requires `.[ml]`). |
| `EMBEDDING_DIM` | No | `512` | Face embedding vector size (must match DB `vector(512)`). |
| `EMBEDDING_MODEL_NAME` | No | `deterministic-v1` | Model tag stored with each enrolled embedding. |
| `EMBEDDING_INSIGHTFACE_MODEL` | No | `buffalo_l` | InsightFace model pack when backend is `insightface`. |
| `EMBEDDING_DET_SIZE` | No | `640` | Detector input size for InsightFace. |
| `EMBEDDING_THREADS` | No | `0` (all) | Processor cores the face model may use in this program. The production installation gives the API 2 (`API_EMBEDDING_THREADS`), so that the live view, ZIP imports and search by photo leave the other cores to the workers: without it, five live views or one ZIP import made the cameras' results 13 s late in the [load test](../loadtest/REPORT.md). |
| `MATCH_MIN_SIMILARITY` | No | `0.92` | Minimum cosine similarity to accept a match (~0.40 for InsightFace). Can be changed on the dashboard's Settings page, which then wins. |
| `EMBED_MAX_FACES_PER_FRAME` | No | `20` | Max faces to embed/match per JPEG, largest first. The worker logs a warning when a frame has more. |
| `IDENTITY_MAX_PHOTOS` | No | `10` | Max reference photos per person and embedding model. |
| `VISIT_MAX_FRAMES` | No | `300` | Finalize a visit after this many frames; later frames continue in a new visit. Also caps the frames taken from one video. |
| `VISIT_MIN_MATCHES` | No | `2` | Frames in which someone must be recognised before a visit is named after them (`1` if the visit has only one frame with faces). |
| `VISIT_IDLE_TIMEOUT_SECONDS` | No | `60` | Finalize a visit when no frame has arrived for this long and `visit_end` was not sent. |
| `OBJECT_DETECTION` | No | `auto` | Looking for animals, vehicles, things people carry and people whose face is not seen, beside the faces. `auto`: with the real face model, the YOLOX-s model when its file is there (otherwise a warning, and faces only); with the stand-in face model, the stand-in. `off`, `yolox` (refuses to start without the file) or `deterministic` (tests: finds what a photo says, as `FR-THINGS:dog,2*car;` in its bytes). See [Things and animals](how-to/things-and-animals.md). |
| `OBJECT_MODEL_PATH` | No | (empty) | The YOLOX-s file; empty means `models/yolox_s/yolox_s.onnx` beside the face model, where `python -m fr_ops model` downloads it. |
| `OBJECT_DETECTION_SIZE` | No | `640` | Side of the square a photo is scaled to for finding things (320–1280, a multiple of 32). |
| `OBJECT_MIN_CONFIDENCE` | No | `0.5` | How sure the model must be (0–1) that something is there. |
| `OBJECT_MIN_FRAMES` | No | `2` | Cameras that send photos without a visit: in how many photos within `VOTE_WINDOW_SECONDS` a kind must be seen before it is reported (at most `VOTE_WINDOW_SIZE`). |
| `OBJECT_QUIET_SECONDS` | No | `300` | Cameras that send photos without a visit: a kind is reported again only after it was not seen for this long, so that a dog asleep at the door is one visit. |
| `VISIT_REDIS_TTL_SECONDS` | No | `300` | How long a finalized visit is remembered so late frames are ignored. |
| `VISIT_TRACK_IOU_THRESHOLD` | No | `0.25` | Min bbox IoU to link faces into one visit track. |
| `VISIT_TRACK_EMB_THRESHOLD` | No | `0.40` | Min embedding cosine to link faces into one visit track. |
| `VIDEO_SAMPLE_FPS` | No | `2` | Target FPS when sampling JPEGs from `POST /ingest/video`. Long videos are sampled less often, so that the whole clip is covered. |
| `VIDEO_MAX_FRAMES` | No | `240` | Max frames extracted per video upload (2 minutes at 2 FPS before sampling thins out). |
| `VIDEO_MAX_UPLOAD_BYTES` | No | `52428800` | Max video upload size (50 MiB). |
| `VOTE_WINDOW_SIZE` | No | `5` | Max recent frames remembered per device/camera in Redis. |
| `VOTE_WINDOW_SECONDS` | No | `30` | Vote age limit for consensus. |
| `VOTE_MIN_MATCHES` | No | `3` | Recent frames a person must appear in before an event is committed. |
| `EVENT_COOLDOWN_SECONDS` | No | `60` | Cooldown after a committed event, per person and camera. Strangers are told apart by their faces. |
| `NOTIFICATION_CHANNEL` | No | `log` | Notification channel. Only `log` is available so far; others are refused at startup. Whether an event's alert is sent depends on the groups of the people in it and the dashboard's alert rules; one that is not is recorded as `suppressed`. |
| `NOTIFICATION_DESTINATION` | No | `local://log` | Destination string stored on `notifications` rows. |

### Worker-only environment variables

| Variable | Required | Default | Description |
| -------- | -------- | ------- | ----------- |
| `WORKER_GROUP_ID` | No | `fr-worker` | Kafka consumer group ID. The same group resumes from its last committed offsets. |
| `WORKER_MAX_MESSAGES` | No | unlimited | Exit after N valid messages (0 = unlimited). |
| `WORKER_IDLE_TIMEOUT_S` | No | `30` when `MAX_MESSAGES` set | Stop polling after N seconds. |
| `WORKER_AUTO_OFFSET_RESET` | No | `earliest` | `earliest` or `latest` for new consumer groups. |
| `WORKER_RETRY_SECONDS` | No | `120` | How long to retry one frame while Postgres, Redis or object storage is down, before exiting (max 240). |
| `KAFKA_TOPIC_FRAMES_FAILED` | No | `frames.failed` | Frames that can never be processed are copied here, then skipped. |
| `WORKER_WARM_UP` | No | `true` | When it starts, the worker reads into the database's memory what the cameras' photos need, while its face model loads: the registered faces and their index, and the indexes each new visit is added to (about 0.5 GB with a million visits). Needs the extension `pg_prewarm` (migration 0012); without it the worker starts as before. See [database memory](#database-memory). |

### Settings for production

With `APP_ENV=prod`, the API, the worker, `enroll` and `config_check` refuse to start while one of these is true. The message names all of them at once, and never shows a password:

| Setting | Refused |
| ------- | ------- |
| `AUTH_MODE` | `disabled` |
| `ADMIN_API_TOKEN` | Shorter than 32 characters, like the published example. Empty is allowed: then nobody can register faces |
| `TOOLS_REGISTER_ENABLED` | `true`, because that page needs no sign-in |
| `DATABASE_URL`, `REDIS_URL` | No password, or a well-known one such as `app` |
| `S3_SECRET_KEY` | A well-known one such as `minioadmin` |
| `KAFKA_PASSWORD` | Missing or well-known |
| `EMBEDDING_BACKEND` | `deterministic`, the stand-in for tests |

Make a token or password with `openssl rand -hex 32`. Check the settings with `python -m fr_core.config_check`.

`infra/docker-compose.yml` is for local use: its passwords are fixed and well known, so production mode does not start with it. [Run in production](how-to/run-in-production.md) describes the installation that makes its own.

**Not checked:** whether connections are encrypted. Keep unencrypted ones inside a private network. Nothing is refused in `local` and `staging`; the API only logs a warning when other devices can reach it with such settings.

### Database memory

The production installation starts PostgreSQL with more memory than its defaults, for the face indexes: `shared_buffers=1GB`, `effective_cache_size=3GB`, `maintenance_work_mem=1GB`, sized for a server with 8 GB or more. Change them in `infra/production/.env`:

| Variable | Default | Guide |
| -------- | ------- | ----- |
| `POSTGRES_SHARED_BUFFERS` | `1GB` | A quarter of the server's memory |
| `POSTGRES_EFFECTIVE_CACHE_SIZE` | `3GB` | Three quarters of the server's memory |
| `POSTGRES_MAINTENANCE_WORK_MEM` | `1GB` | Memory for building an index. The vector index of 20,000 registered faces is 52 MB; one of a million faces would need 1.3 GB, which is why visit faces are searched by fingerprints instead (see the load test report) |
| `POSTGRES_SHM_SIZE` | `2g` | Shared memory of the database container. Keep it larger than `POSTGRES_MAINTENANCE_WORK_MEM`: an index is built by several processes in shared memory, and the build fails with `could not resize shared memory segment` when it does not fit |

New indexes are built without stopping the saving of results (`CREATE INDEX CONCURRENTLY`), but the API and the workers only start once the update is done, and with a large history that takes a while: migration 0010, which reads every event and face once, took 29 s with a million visits. So update in two steps, as [run in production](how-to/run-in-production.md#keep-it-running) says: first `docker compose run --rm migrate` while the old version goes on working, then `docker compose up -d`. While the update fills its new tables from the events and faces there are (`event_people`, `event_summary`, `event_face_bits`), the old version's results wait, and are saved after. To give one update more memory for its indexes: `docker compose run --rm -e PGOPTIONS="-c maintenance_work_mem=1500MB" migrate`.

**After a restart** the database's memory is empty, and the first photos wait for the disk: in the load test with a million visits, cameras were 13 s late for the first two minutes. Two things fill it again. Both Compose files load `pg_prewarm` (`shared_preload_libraries=pg_prewarm`), with which the database writes down what it has in memory every 5 minutes and reads it in again when it starts; and each worker reads in what photos need when it starts (`WORKER_WARM_UP`). A database of your own needs `shared_preload_libraries=pg_prewarm` in its settings for the first; migration 0012 installs the extension where the database allows it, and logs a warning where not (some hosted databases), and everything else works as before.

See the [load test report](../loadtest/REPORT.md#a-million-visits-december-2026) for what a million visits need.

The `buffalo_l` face model may only be used for non-commercial research. A product needs a [licence](https://www.insightface.ai/solutions/face-recognition-licensing) or another model.

### Request limits

Above a limit, the answer is `429` with `Retry-After` in seconds. A minute's worth may be used at once, and comes back evenly. A camera that sends 2 photos a second uses 120 of its 300 photos a minute.

- **Several cameras behind one address** (a router, for example) share `RATE_LIMIT_REQUESTS`. Asking for results counts too.
- **Behind a proxy or tunnel** all requests seem to come from the proxy. On the same machine, the real address is taken from `X-Forwarded-For`. If the proxy runs elsewhere, set `FORWARDED_ALLOW_IPS` to its address (read by uvicorn); otherwise everybody shares one limit.
- **After too many wrong admin tokens**, the right one is refused too from that address, until `Retry-After` has passed.
- The counts are kept per API process and start again when it restarts.

### Observability (MLflow, Prometheus)

Install extras: `pip install -e ".[observability]"`. See [Observability how-to](how-to/observability.md).

| Variable | Required | Default | Description |
| -------- | -------- | ------- | ----------- |
| `METRICS_ENABLED` | No | `true` | Expose Prometheus metrics from ingest (`/metrics`) and worker (port `WORKER_METRICS_PORT`). |
| `WORKER_METRICS_PORT` | No | `9101` | Host port for worker Prometheus scrape endpoint. |
| `MLFLOW_ENABLED` | No | `false` | Log enrollment runs to MLflow when `true`. |
| `MLFLOW_TRACKING_URI` | No | `http://localhost:5000` | MLflow tracking server URL. |
| `MLFLOW_EXPERIMENT_NAME` | No | `face-recognition` | MLflow experiment name. |
| `MLFLOW_S3_ENDPOINT_URL` | No | same as `S3_ENDPOINT` | S3 endpoint for MLflow artifacts (MinIO locally). |
| `MLFLOW_LOG_MATCHES` | No | `false` | Log each worker match as an MLflow run (verbose). |

## Worker audit stages

Each processed frame writes rows to `audit_log` with these `stage` values, about five a frame. They are deleted after `AUDIT_RETENTION_DAYS`:

| `stage` | When |
| ------- | ---- |
| `stage4.worker` | Object store fetch |
| `stage5.match` | Embedding + pgvector search |
| `stage6.voting` | Redis vote / event commit / cooldown |
| `stage6.things` | Things reported from a photo without a visit (only when there were any) |
| `stage7.notify` | Notification dispatch |

See [Stage reference](stages/README.md) for behavior and idempotency rules.

## Security notes

- Never commit `.env` or real credentials. `.env` is gitignored.
- For production, prefer a secrets manager and inject env vars at deploy time; `.env` files are for local development only.
- When exposing `fr_ingest` (LAN or tunnel), set a strong `ADMIN_API_TOKEN` (never the one from the examples), set `TOOLS_REGISTER_ENABLED=false` unless you intend open webcam enroll, prefer `AUTH_MODE=required` for device ingest (`/ingest/frame`, `/ingest/video`, `/ingest/result`, `/ingest/visit`), and keep Docker + worker running for the tunnel to work.
- If JWTs include a `device_id` claim, it must match the multipart `device_id` on ingest, and results and visits of other devices look `pending`. A token **without** that claim can read the results of all devices.
- Requests sent by other websites in somebody's browser are refused (`403`). Cameras and command-line tools are not affected.
- Personal data: photos expire after `FRAME_RETENTION_DAYS`; visits of unknown people, with their face data, after `UNKNOWN_RETENTION_DAYS`. Each visit keeps the face data it saw, for search by photo, until it is deleted. Consent is recorded per person on the dashboard. Events, notifications and the audit log keep names and times until a person is erased (`DELETE /identities/{id}?erase=true`).
- Local Compose maps Postgres to host port **5433** by default (see `.env.example`) so it does not collide with a native Windows Postgres on `5432`.

## Kafka message schema (ingestion -> workers)

After a frame is stored in object storage, producers should emit a JSON payload matching `FrameIncomingMessage` in `src/fr_core/schemas.py`:

| Field | Type | Description |
| ----- | ---- | ----------- |
| `request_id` | string | Correlation id returned to the client (for example HTTP 202). |
| `device_id` | string | Logical device identifier. |
| `camera_name` | string | Camera label on the device. |
| `timestamp_ms` | integer | Epoch milliseconds. |
| `s3_key` | string | Key in the raw frames bucket, not raw bytes in Kafka. |
| `location` | string or null | Optional human-readable or structured location. |
| `quality_hints` | object or null | Optional cheap hints from ingestion (for example brightness). |

Serializing with Pydantic's `model_dump_json()` keeps field names and types consistent across services.

## Database migrations (Stage 2)

Stage 2 adds Alembic plus shared SQLAlchemy metadata in `src/fr_core/db/`.

- Apply all migrations: `.\.venv\Scripts\python -m alembic upgrade head`
- Create a new revision after schema changes: `.\.venv\Scripts\python -m alembic revision -m "describe change"`
- Inspect current revision: `.\.venv\Scripts\python -m alembic current`

The initial schema creates these tables:

| Table | Purpose |
| ----- | ------- |
| `identities` | Known people enrolled for matching |
| `identity_embeddings` | pgvector face embeddings per identity and model (Stage 5) |
| `events` | Recognition outcomes and object-storage references for an observed event |
| `notifications` | Delivery records tied to an `event` |
| `audit_log` | Stage-by-stage processing trace entries |
| `feedback` | Human corrections and labeling actions (schema only; [planned implementation](future/feedback-and-retraining.md)) |
