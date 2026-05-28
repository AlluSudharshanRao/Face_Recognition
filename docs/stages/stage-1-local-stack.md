# Stage 1 — Local infrastructure

## Purpose

Run **cloud-parity dependencies** on a developer machine: PostgreSQL with pgvector, Redis, MinIO (S3 API), and Redpanda (Kafka API). Application code in Stages 3–7 assumes these endpoints match [`.env.example`](../../.env.example).

## Gate

| Check | How |
| ----- | --- |
| pgvector | `SELECT extname FROM pg_extension WHERE extname = 'vector'` → one row |
| Redis | `PING` → `PONG` |
| MinIO | Put and get test object in `frames-raw` |
| Kafka | Produce and consume on `frames.incoming` |

Automated: `powershell -File infra/verify-stage1.ps1`

## Architecture

```mermaid
flowchart TB
  subgraph host [Developer host]
    app[Python services]
  end
  subgraph compose [docker compose]
    pg[(Postgres 16 + pgvector)]
    redis[(Redis 7)]
    minio[MinIO]
    redpanda[Redpanda]
    minio_init[minio-init]
    rp_init[redpanda-init]
  end

  app -->|5432| pg
  app -->|6379| redis
  app -->|9000| minio
  app -->|19092| redpanda
  minio_init --> minio
  rp_init --> redpanda
```

## Services

| Service | Image / role | Host port | Credentials |
| ------- | ------------ | --------- | ----------- |
| `postgres` | `pgvector/pgvector:pg16` | 5432 | `app` / `app`, DB `app` |
| `redis` | Redis 7 | 6379 | no password |
| `minio` | MinIO | 9000 API, 9001 console | `minioadmin` / `minioadmin` |
| `redpanda` | Kafka API | 19092 | PLAINTEXT local |

**Init jobs:**

- `minio-init` — creates buckets `frames-raw`, `frames-crops`, `frames-events`, `models`
- `redpanda-init` — creates topic `frames.incoming` (3 partitions)

**Postgres init SQL:** `infra/postgres/init/01-extensions.sql` → `CREATE EXTENSION vector`

## Sequence: first-time bring-up

```mermaid
sequenceDiagram
  participant Dev as Developer
  participant DC as Docker Compose
  participant PG as Postgres
  participant Init as init containers

  Dev->>DC: docker compose up -d
  DC->>PG: start + run 01-extensions.sql
  DC->>Init: minio-init, redpanda-init
  Init-->>DC: buckets + topic ready
  Dev->>DC: verify-stage1.ps1
```

## Key files

| Path | Role |
| ---- | ---- |
| `infra/docker-compose.yml` | Service definitions |
| `infra/verify-stage1.ps1` | Stage 1 gate script |
| `infra/README.md` | Ports and commands |

## Configuration mapping

| `.env` variable | Points to |
| --------------- | --------- |
| `DATABASE_URL` | `postgresql+psycopg://app:app@localhost:5432/app` |
| `REDIS_URL` | `redis://localhost:6379/0` |
| `KAFKA_BROKERS` | `localhost:19092` |
| `S3_ENDPOINT` | `http://localhost:9000` |

## Operations

```powershell
# Start
docker compose -f infra/docker-compose.yml up -d

# Status
docker compose -f infra/docker-compose.yml ps

# Stop (keep data)
docker compose -f infra/docker-compose.yml down

# Wipe volumes (destructive)
docker compose -f infra/docker-compose.yml down -v
```

How-to: [Run local stack](../how-to/run-local-stack.md)

## Failure modes

| Symptom | Likely cause |
| ------- | ------------- |
| Port already in use | Another Postgres/Redis on 5432/6379 |
| `verify-stage1` Kafka hang | Fixed in script via partition-aware consume; ensure Redpanda healthy |
| Connection timeout from app | Compose not running or wrong host in `.env` |

## Tests

- `tests/integration/test_stage1_local_stack.py` (requires Docker)

## Next

[Stage 2 — Database](stage-2-database.md)
