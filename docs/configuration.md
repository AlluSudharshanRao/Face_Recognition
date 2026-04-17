# Configuration reference

Runtime configuration is loaded from the process environment and optional **local** files `.env` / `.env.local` (see `AppSettings` in `src/fr_core/settings.py`). Values are validated at startup; missing required fields cause an immediate error.

## Environment variables

| Variable | Required | Default | Description |
| -------- | -------- | ------- | ----------- |
| `APP_ENV` | No | `local` | Deployment flavor: `local`, `staging`, or `prod`. |
| `DATABASE_URL` | Yes | — | SQLAlchemy-style URL for PostgreSQL (e.g. `postgresql+psycopg://user:pass@host:5432/db`). |
| `REDIS_URL` | Yes | — | Redis connection URL (e.g. `redis://localhost:6379/0`). |
| `KAFKA_BROKERS` | Yes | — | Comma-separated or single broker list (e.g. `localhost:19092`). Format may be refined when the producer client is added. |
| `KAFKA_TOPIC_FRAMES_INCOMING` | No | `frames.incoming` | Topic name for validated frame jobs. |
| `S3_ENDPOINT` | Yes | — | S3-compatible API endpoint (MinIO locally, e.g. `http://localhost:9000`). |
| `S3_ACCESS_KEY` | Yes | — | S3 access key id. |
| `S3_SECRET_KEY` | Yes | — | S3 secret key. |
| `S3_BUCKET_RAW` | Yes | — | Bucket for raw uploaded frames. |
| `S3_BUCKET_CROPS` | Yes | — | Bucket for face crops. |
| `S3_BUCKET_EVENTS` | Yes | — | Bucket for event thumbnails / assets. |
| `S3_BUCKET_MODELS` | Yes | — | Bucket for model artifacts. |
| `AUTH_MODE` | No | `required` | `required`: JWT public key must be set. `disabled`: local-only shortcut until ingestion JWT is implemented. |
| `JWT_PUBLIC_KEY_PEM` | When `AUTH_MODE=required` | — | PEM-encoded public key for RS256 verification (multiline or `\n` escapes). |
| `LOG_LEVEL` | No | `INFO` | Logging verbosity for application code. |

## Security notes

- **Never commit** `.env` or real credentials. `.env` is gitignored.
- For production, prefer a secrets manager and inject env vars at deploy time; `.env` files are for local development only.

## Kafka message schema (ingestion → workers)

After a frame is stored in object storage, producers should emit a JSON payload matching `FrameIncomingMessage` in `src/fr_core/schemas.py`:

| Field | Type | Description |
| ----- | ---- | ----------- |
| `request_id` | string | Correlation id returned to the client (e.g. HTTP202). |
| `device_id` | string | Logical device identifier. |
| `camera_name` | string | Camera label on the device. |
| `timestamp_ms` | integer | Epoch milliseconds. |
| `s3_key` | string | Key in the raw frames bucket (not raw bytes in Kafka). |
| `location` | string or null | Optional human-readable or structured location. |
| `quality_hints` | object or null | Optional cheap hints from ingestion (e.g. brightness). |

Serializing with Pydantic’s `model_dump_json()` keeps field names and types consistent across services.
