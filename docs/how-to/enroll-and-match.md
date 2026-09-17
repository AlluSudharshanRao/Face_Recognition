# How to enroll identities and match faces

> Stage reference: [stage-5-embeddings.md](../stages/stage-5-embeddings.md)

## Prerequisites

```powershell
docker compose -f infra/docker-compose.yml up -d
copy .env.example .env
.\.venv\Scripts\pip install -e ".[test]"
.\.venv\Scripts\python -m alembic upgrade head
```

## Backends

| `EMBEDDING_BACKEND` | Needs | Notes |
| ------------------- | ----- | ----- |
| `deterministic` (default) | nothing extra | SHA256 stub — stable CI / local without ML weights |
| `insightface` | `pip install -e ".[ml]"` | Real detection + ArcFace-style 512-d embeddings (`buffalo_l`) |

### Real faces (InsightFace)

```powershell
.\.venv\Scripts\pip install -e ".[ml]"
```

In `.env`:

```env
EMBEDDING_BACKEND=insightface
EMBEDDING_DIM=512
EMBEDDING_MODEL_NAME=insightface-buffalo_l
EMBEDDING_INSIGHTFACE_MODEL=buffalo_l
MATCH_MIN_SIMILARITY=0.40
```

First run downloads model packs under `%USERPROFILE%\.insightface` (or `~/.insightface`). Restart **fr_worker** after changing backend so it reloads the embedder.

**Re-enroll** all identities after switching backends or `EMBEDDING_MODEL_NAME` — vectors are not comparable across models.

## Enroll

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\alice.jpg
```

With InsightFace the image must contain a detectable face; otherwise the CLI exits with code `2`.

## Match

1. Start ingest + worker
2. `POST /ingest/frame` with a JPEG of the same person (or same bytes for the stub)
3. After enough agreeing votes (`VOTE_MIN_MATCHES`), an `events` row is committed

## Config knobs

| Variable | Default | Notes |
| -------- | ------- | ----- |
| `EMBEDDING_BACKEND` | `deterministic` | `deterministic` \| `insightface` |
| `EMBEDDING_DIM` | `512` | Must match DB `vector(512)` |
| `EMBEDDING_MODEL_NAME` | `deterministic-v1` | Tag on rows; auto-rewrites for InsightFace if left as stub name |
| `MATCH_MIN_SIMILARITY` | `0.92` | Use ~`0.40` for InsightFace |

## Related

- [Stage 5](../stages/stage-5-embeddings.md)
- [Configuration](../configuration.md)
- [Run worker](run-worker.md)
