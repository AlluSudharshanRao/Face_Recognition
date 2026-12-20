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

## Register / enroll

**HTTP (preferred for remote/terminal testing from another device):**

```powershell
curl.exe -X POST "http://127.0.0.1:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@.\alice.jpg;type=image/jpeg"
```

See [Register identities](register-identities.md) for LAN / Cloudflare Tunnel exposure. The API does **not** open a camera — it only accepts an uploaded JPEG.

**CLI:**

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\alice.jpg
```

With InsightFace the image must show one clear face; otherwise the CLI exits with code `2` (HTTP returns `422`). If the name or the face already belongs to another person, it exits with code `3` (HTTP `409`) and changes nothing; add `--separate-person` if it really is somebody else. See [Same name, same face](register-identities.md#same-name-same-face).

## Match

1. Start ingest + worker
2. `POST /ingest/frame` with a JPEG of the same person (or same bytes for the stub); optional `wait_seconds` or `GET /ingest/result/{request_id}` for the **per-frame** match
3. After enough agreeing votes (`VOTE_MIN_MATCHES`), an `events` row is committed

## Config knobs

| Variable | Default | Notes |
| -------- | ------- | ----- |
| `EMBEDDING_BACKEND` | `deterministic` | `deterministic` \| `insightface` |
| `EMBEDDING_DIM` | `512` | Must match DB `vector(512)` |
| `EMBEDDING_MODEL_NAME` | `deterministic-v1` | Tag on rows; auto-rewrites for InsightFace if left as stub name |
| `MATCH_MIN_SIMILARITY` | `0.92` | Use ~`0.40` for InsightFace |

## Related

- [Register identities (HTTP)](register-identities.md)
- [Stage 5](../stages/stage-5-embeddings.md)
- [Configuration](../configuration.md)
- [Run worker](run-worker.md)

## Switching embedding dimensions

Alembic revision `20260916_0003` archives the gallery for the previous vector dimension and restores the gallery for the target dimension when available. The worker searches only the active gallery. Enroll new reference images when switching to a dimension that has no saved gallery.
