# How to run the local stack (Stage 1)

> Stage reference: [stage-1-local-stack.md](../stages/stage-1-local-stack.md)

This procedure starts **PostgreSQL (with pgvector)**, **Redis**, **MinIO**, and **Redpanda** using Compose. It matches [`.env.example`](../../.env.example) defaults for local development.

## Prerequisites

- **Docker Desktop** (or Docker Engine + Compose v2) running on Windows, macOS, or Linux.
- Host ports **5433** (Postgres → container 5432), **6379**, **9000**, **9001**, **19092**, **9644**, **18081**, **18082** available. Compose maps Postgres to **5433** so it does not collide with a native Windows Postgres on 5432 — match `DATABASE_URL` in `.env.example`.

All ports are published on `127.0.0.1` only, because these services use default passwords and store face data. Other machines reach the pipeline through the ingestion API, not through these ports.

## Start services

From the **repository root**:

```powershell
docker compose -f infra/docker-compose.yml up -d
```

Wait until all services are healthy (first start may take 1–2 minutes while images download):

```powershell
docker compose -f infra/docker-compose.yml ps
```

One-off init containers (`minio-init`, `redpanda-init`) should show `Exited (0)` after success.

## Verify PostgreSQL + pgvector

Quick gate (recommended):

```powershell
powershell -ExecutionPolicy Bypass -File infra/verify-stage1.ps1
```

Manual checks (if you want to troubleshoot individual components):

```powershell
docker compose -f infra/docker-compose.yml exec postgres psql -U app -d app -c "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"
```

Expect one row for `vector`.

## Verify Redis

```powershell
docker compose -f infra/docker-compose.yml exec redis redis-cli PING
```

Expect `PONG`.

## Verify MinIO

API health (from host):

```powershell
curl.exe -s -o NUL -w "%{http_code}" http://localhost:9000/minio/health/live
```

Expect `200`.

Console: open `http://localhost:9001` and sign in with `minioadmin` / `minioadmin`.

Confirm bucket creation succeeded:

```powershell
docker compose -f infra/docker-compose.yml logs minio-init
```

You should see `Buckets ready.` Open the MinIO console at `http://localhost:9001` (login `minioadmin` / `minioadmin`) and verify the four buckets exist.

## Verify Redpanda / Kafka

```powershell
docker compose -f infra/docker-compose.yml logs redpanda-init
docker compose -f infra/docker-compose.yml exec redpanda rpk topic describe frames.incoming --brokers 127.0.0.1:9092
```

Smoke produce (append one message to the topic):

```powershell
echo smoke-test | docker compose -f infra/docker-compose.yml exec -T redpanda rpk topic produce frames.incoming --brokers 127.0.0.1:9092
```

Optional: consume one message (flag names vary by `rpk` version):

```powershell
docker compose -f infra/docker-compose.yml exec redpanda rpk topic consume frames.incoming -n 1 --brokers 127.0.0.1:9092
```

## Application config check

With `.env` copied from `.env.example` (unchanged defaults work with this stack):

```powershell
.\.venv\Scripts\python -m fr_core.config_check
```

Expect `config_check: OK`.

## Troubleshooting

- **Port already in use:** stop the conflicting service or change the left-hand side of `ports:` mappings in `infra/docker-compose.yml` and update `.env` URLs accordingly.
- **Redpanda stays unhealthy:** increase Docker memory; ensure no VPN/firewall blocks localhost ports. Inspect logs: `docker compose -f infra/docker-compose.yml logs redpanda`.
- **Postgres init script did not run:** `01-extensions.sql` only runs on **first** volume creation. To re-run from scratch: `docker compose -f infra/docker-compose.yml down -v` (destructive) then `up -d` again.
