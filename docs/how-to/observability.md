# Observability: MLflow, MinIO, Prometheus, Grafana

Local experiment tracking and monitoring for the face-recognition pipeline.

## Architecture

| Component | Role | Local URL |
| --------- | ---- | --------- |
| **MinIO** | Object storage for frames, models, **MLflow artifacts** | API `http://localhost:9000`, console `http://localhost:9001` |
| **MLflow** | Experiment tracking UI; backend DB in Postgres; artifacts on `s3://mlflow/artifacts` | `http://localhost:5000` |
| **Prometheus** | Scrapes `/metrics` from `fr_ingest` and `fr_worker` on the host | `http://localhost:9090` |
| **Grafana** | Dashboards over Prometheus | `http://localhost:3000` (admin / admin) |

```mermaid
flowchart LR
  ingest[fr_ingest :8000/metrics]
  worker[fr_worker :9101/metrics]
  prom[Prometheus]
  graf[Grafana]
  mlflow[MLflow :5000]
  minio[(MinIO)]
  pg[(Postgres mlflow DB)]

  ingest --> prom
  worker --> prom
  prom --> graf
  mlflow --> pg
  mlflow --> minio
  enroll[fr_core.enroll] --> mlflow
```

## Prerequisites

```powershell
pip install -e ".[test,observability]"
```

`observability` installs `mlflow` and `prometheus-client`.

## Start the stack

From repo root:

```powershell
docker compose -f infra/docker-compose.yml up -d
powershell -ExecutionPolicy Bypass -File infra/verify-observability.ps1
```

**Note:** The `mlflow` Postgres database is created on **first** Postgres volume init (`infra/postgres/init/02-mlflow-database.sql`). If Postgres already existed, create it once:

```powershell
docker exec face-recognition-local-postgres-1 psql -U app -d app -c "CREATE DATABASE mlflow;"
```

## Environment variables

Add to `.env` (see [`.env.example`](../../.env.example)):

```env
METRICS_ENABLED=true
WORKER_METRICS_PORT=9101

MLFLOW_ENABLED=true
MLFLOW_TRACKING_URI=http://localhost:5000
MLFLOW_EXPERIMENT_NAME=face-recognition
MLFLOW_S3_ENDPOINT_URL=http://localhost:9000
```

MinIO credentials for MLflow match `S3_ACCESS_KEY` / `S3_SECRET_KEY` (`minioadmin` locally).

## Run application services

Terminal A — ingestion (metrics on port 8000):

```powershell
.\.venv\Scripts\python -m fr_ingest
```

Terminal B — worker (metrics on port 9101):

```powershell
.\.venv\Scripts\python -m fr_worker
```

### Verify metrics

```powershell
curl.exe http://localhost:8000/metrics
curl.exe http://localhost:9101/metrics
```

In Prometheus → **Status → Targets**, `fr_ingest` and `fr_worker` should be **UP** when apps are running (scraped via `host.docker.internal`).

### Grafana

1. Open `http://localhost:3000` — login `admin` / `admin`
2. Open dashboard **Face recognition pipeline** (provisioned under folder *Face Recognition*)

## MLflow experiment tracking

### Enrollment runs

With `MLFLOW_ENABLED=true`:

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Visitor" --image .\photo.jpg
```

Each enroll logs a run under experiment `face-recognition` with the person's id and the model settings. Name and photo are left out, because erasing a person does not reach MLflow. Runs made by older versions contain both; delete them in the MLflow UI if needed.

### UI

Open `http://localhost:5000` → select experiment **face-recognition** → browse runs and artifacts.

### Optional per-match logging

Set `MLFLOW_LOG_MATCHES=true` to log every worker match as a separate run (verbose; off by default).

## Prometheus metrics reference

| Metric | Labels | Source |
| ------ | ------ | ------ |
| `fr_ingest_http_requests_total` | method, path (the route, such as `/ingest/result/{request_id}`), status | Ingest middleware |
| `fr_ingest_http_request_duration_seconds` | method, path | Ingest middleware |
| `fr_worker_messages_processed_total` | device_id (first 100 devices, then `other`) | Worker |
| `fr_worker_messages_skipped_total` | — | Worker |
| `fr_worker_events_committed_total` | result (`commit_match`, `commit_unknown`) | Worker voting |
| `fr_worker_processing_errors_total` | — | Worker |

## Disable locally

```env
METRICS_ENABLED=false
MLFLOW_ENABLED=false
```

Services still run; metrics endpoints return minimal output or no-op.

## Production notes

- Point `MLFLOW_TRACKING_URI` and `MLFLOW_S3_ENDPOINT_URL` at managed services (not localhost MinIO).
- Run Prometheus/Grafana as platform monitoring; scrape service discovery instead of `host.docker.internal`.
- Restrict Grafana and MLflow UI with auth / network policy.

## Related

- [Run local stack](run-local-stack.md)
- [Enroll and match](enroll-and-match.md)
- [Configuration](../configuration.md)
