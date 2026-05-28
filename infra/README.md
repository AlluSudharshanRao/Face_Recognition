# Local infrastructure (Stage 1)

Docker Compose stack: **PostgreSQL 16 + pgvector**, **Redis 7**, **MinIO**, **Redpanda** (Kafka-compatible API).

## Commands (from repository root)

```powershell
docker compose -f infra/docker-compose.yml up -d
docker compose -f infra/docker-compose.yml ps
powershell -ExecutionPolicy Bypass -File infra/verify-stage1.ps1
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
| Postgres  | 5432      | user `app`, password `app`, database `app` |
| Redis     | 6379      | no password |
| MinIO API | 9000      | `minioadmin` / `minioadmin` |
| MinIO UI  | 9001      | same |
| Kafka API | 19092     | broker list for apps on host: `localhost:19092` |

Buckets `frames-raw`, `frames-crops`, `frames-events`, `models` are created by `minio-init`. Topic `frames.incoming` (3 partitions) is created by `redpanda-init`.

Full verification steps: [Run local stack](../docs/how-to/run-local-stack.md).

Stage reference: [Stage 1 — Local stack](../docs/stages/stage-1-local-stack.md).
