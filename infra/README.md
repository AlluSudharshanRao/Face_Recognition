# Local infrastructure (Stage 1+)

For local use. The installation for real use is in [production/](production/docker-compose.yml): [run in production](../docs/how-to/run-in-production.md).

Docker Compose stack: **PostgreSQL 16 + pgvector**, **Redis 7**, **MinIO**, **Redpanda**, **MLflow**, **Prometheus**, **Grafana**.

## Commands (from repository root)

```powershell
docker compose -f infra/docker-compose.yml up -d
docker compose -f infra/docker-compose.yml ps
powershell -ExecutionPolicy Bypass -File infra/verify-stage1.ps1
powershell -ExecutionPolicy Bypass -File infra/verify-observability.ps1
```

Stop containers (keep volumes):

```powershell
docker compose -f infra/docker-compose.yml down
```

Remove volumes (wipe DB and broker data):

```powershell
docker compose -f infra/docker-compose.yml down -v
```

## Defaults

| Service   | Host port | Credentials / notes |
| --------- | --------- | -------------------- |
| Postgres  | 5433      | user `app`, password `app`, database `app` (host 5433 → container 5432) |
| Redis     | 6379      | no password |
| MinIO API | 9000      | `minioadmin` / `minioadmin` |
| MinIO UI  | 9001      | same |
| Kafka API | 19092     | broker list for apps on host: `127.0.0.1:19092` (not `localhost`, which can mean IPv6) |
| MLflow    | 5000      | tracking UI; artifacts on MinIO bucket `mlflow` |
| Prometheus | 9090     | scrapes app metrics on host |
| Grafana   | 3000      | `admin` / `admin`; dashboard *Face recognition pipeline* |

Buckets `frames-raw`, `frames-crops`, `frames-events`, `models`, `mlflow` are created by `minio-init`. Topic `frames.incoming` (3 partitions) is created by `redpanda-init`.

Full verification steps: [Run local stack](../docs/how-to/run-local-stack.md). Observability: [MLflow and monitoring](../docs/how-to/observability.md).

Stage reference: [Stage 1 — Local stack](../docs/stages/stage-1-local-stack.md).
