# Configuration reference

Runtime configuration is loaded from the process environment and optional local files `.env` / `.env.local` (see `AppSettings` in `src/fr_core/settings.py`). Values are validated at startup; missing required fields cause an immediate error.

`DATABASE_URL` is also read by the Stage 2 Alembic environment via `DatabaseSettings`, so migrations can run without requiring every non-database variable to be set.

## Environment variables

| Variable | Required | Default | Description |
| -------- | -------- | ------- | ----------- |
| `APP_ENV` | No | `local` | Deployment flavor: `local`, `staging`, or `prod`. |
| `DATABASE_URL` | Yes | - | SQLAlchemy-style URL for PostgreSQL (for example `postgresql+psycopg://user:pass@host:5432/db`). |
| `REDIS_URL` | Yes | - | Redis connection URL (for example `redis://localhost:6379/0`). |
| `KAFKA_BROKERS` | Yes | - | Comma-separated or single broker list (for example `localhost:19092`). Format may be refined when the producer client is added. |
| `KAFKA_TOPIC_FRAMES_INCOMING` | No | `frames.incoming` | Topic name for validated frame jobs. |
| `S3_ENDPOINT` | Yes | - | S3-compatible API endpoint (MinIO locally, for example `http://localhost:9000`). |
| `S3_ACCESS_KEY` | Yes | - | S3 access key id. |
| `S3_SECRET_KEY` | Yes | - | S3 secret key. |
| `S3_BUCKET_RAW` | Yes | - | Bucket for raw uploaded frames. |
| `S3_BUCKET_CROPS` | Yes | - | Bucket for face crops. |
| `S3_BUCKET_EVENTS` | Yes | - | Bucket for event thumbnails / assets. |
| `S3_BUCKET_MODELS` | Yes | - | Bucket for model artifacts. |
| `AUTH_MODE` | No | `required` | `required`: JWT public key must be set. `disabled`: local-only shortcut until ingestion JWT is implemented. |
| `JWT_PUBLIC_KEY_PEM` | When `AUTH_MODE=required` | - | PEM-encoded public key for RS256 verification (multiline or `\n` escapes). |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity for application code. |

## Security notes

- Never commit `.env` or real credentials. `.env` is gitignored.
- For production, prefer a secrets manager and inject env vars at deploy time; `.env` files are for local development only.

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
| `events` | Recognition outcomes and object-storage references for an observed event |
| `notifications` | Delivery records tied to an `event` |
| `audit_log` | Stage-by-stage processing trace entries |
| `feedback` | Human corrections and labeling actions |
