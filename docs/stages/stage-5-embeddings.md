# Stage 5 — Embeddings and pgvector search

## Purpose

Answer **who is in the frame?** by comparing a face embedding against enrolled identities in PostgreSQL using **pgvector** cosine distance. Local CI uses a **deterministic hash embedder**; production-like local runs can switch to **InsightFace** (`EMBEDDING_BACKEND=insightface`).

## Gate

| Scenario | Expected |
| -------- | -------- |
| Enroll reference image | Row in `identities` + `identity_embeddings` |
| Ingest **same** bytes (stub) / same face (InsightFace) | `stage5.match` → `matched: true` with correct `identity_id` |
| Ingest **different** bytes / different person | `matched: false` (below `MATCH_MIN_SIMILARITY`) |
| No face (InsightFace only) | `stage5.match` → `no_face: true`, treated as unknown |

## Architecture

```mermaid
flowchart LR
  body[JPEG bytes] --> factory[get_embedder]
  factory --> stub[DeterministicEmbedder]
  factory --> ifa[InsightFaceEmbedder]
  stub --> vec[512-d vector]
  ifa --> vec
  vec --> search[search_best_match]
  search --> pg[(identity_embeddings)]
```

## Sequence

```mermaid
sequenceDiagram
  participant W as fr_worker
  participant E as Embedder
  participant PG as PostgreSQL

  W->>W: stage5.match STARTED
  W->>E: embed(jpeg_bytes)
  E-->>W: unit vector[512]
  W->>PG: ORDER BY embedding <=> query LIMIT 1
  PG-->>W: best identity + distance
  alt similarity >= MATCH_MIN_SIMILARITY
    W->>PG: audit matched true
  else
    W->>PG: audit matched false
  end
```

## Register / enroll

Creates an `identities` row with a reference photo. A person can have up to `IDENTITY_MAX_PHOTOS` photos per `EMBEDDING_MODEL_NAME`; the most similar one decides.

**HTTP** (on `fr_ingest`; use from another device via LAN/tunnel — [register how-to](../how-to/register-identities.md)):

```powershell
curl.exe -X POST "http://127.0.0.1:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@.\alice.jpg;type=image/jpeg"
```

**CLI:**

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\alice.jpg
```

**Stdout (CLI):** UUID of new identity, e.g. `550e8400-e29b-41d4-a716-446655440000`

Registering the same person again **adds** the photo. It never replaces one, and a name or face that belongs to somebody else is refused ([rules](../how-to/register-identities.md#same-name-same-face)).

## Matching logic

```python
# Conceptual
similarity = 1.0 - cosine_distance(query, stored_embedding)
if similarity >= MATCH_MIN_SIMILARITY:
    return MatchResult(identity_id, display_name, similarity)
return None  # unknown
```

Only **active** identities participate (`identity_status = active`).

## Audit: `stage5.match`

**Matched:**

```json
{
  "matched": true,
  "identity_id": "550e8400-e29b-41d4-a716-446655440000",
  "display_name": "Alice",
  "similarity": 0.9567,
  "model_name": "deterministic-v1"
}
```

**Unknown:**

```json
{
  "matched": false,
  "min_similarity": 0.92,
  "model_name": "deterministic-v1"
}
```

## Things and animals

The same photo also goes to the model for things and animals (YOLOX-s), unless `OBJECT_DETECTION=off`. What it finds is in `stage5.match` as `things` (each with `kind`, `category`, `confidence`, `bbox`), and in the frame's result. A person whose face was found is left to the face model; kinds set to **Ignore** on the dashboard are dropped here, as if they were not there. A photo with no face at all has the status `no_face`. See [Things and animals](../how-to/things-and-animals.md).

## Configuration

| Variable | Default | Notes |
| -------- | ------- | ----- |
| `EMBEDDING_BACKEND` | `deterministic` | `deterministic` or `insightface` (`pip install -e ".[ml]"`) |
| `EMBEDDING_DIM` | 512 | Must match migration `Vector(512)` |
| `EMBEDDING_MODEL_NAME` | `deterministic-v1` | Tag on embedding rows |
| `EMBEDDING_INSIGHTFACE_MODEL` | `buffalo_l` | InsightFace pack name |
| `MATCH_MIN_SIMILARITY` | 0.92 | Use ~0.40 for InsightFace |

## Production note

Switch backends via `get_embedder()` / `EMBEDDING_BACKEND` without changing:

- Kafka message shape
- S3 key layout  
- `identity_embeddings.model_name` versioning strategy (re-enroll when changing models)

## SQL: inspect embeddings

```sql
SELECT i.display_name, e.model_name, e.created_at
FROM identity_embeddings e
JOIN identities i ON i.id = e.identity_id;
```

## Failure modes

| Situation | Result |
| --------- | ------ |
| No enrolled identities | Always `matched: false` |
| Similar embeddings in DB (test pollution) | Use unique JPEG seeds per test |
| Stage 5 already succeeded | Re-embeds for voting without duplicate audits |

How-to: [Register identities](../how-to/register-identities.md) · [Enroll and match](../how-to/enroll-and-match.md)

## Tests

- `tests/unit/test_embeddings.py`
- `tests/integration/test_vector_store.py`
- `tests/integration/test_stage5_match.py`

## Next

[Stage 6 — Temporal voting](stage-6-voting.md)
