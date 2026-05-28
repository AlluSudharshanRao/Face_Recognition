# Enroll identities and match frames (Stage 5)

> Stage reference: [stage-5-embeddings.md](../stages/stage-5-embeddings.md)

Stage 5 adds **face embeddings** stored in PostgreSQL with **pgvector**, plus worker matching after each ingested frame.

## Prerequisites

- [Local stack](run-local-stack.md) running
- Migrations at head: `python -m alembic upgrade head`
- `.env` copied from [`.env.example`](../../.env.example)

## Enroll a known person

Use a reference JPEG (same format rules as ingestion: valid SOI/EOI).

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\samples\alice.jpg
```

The command prints the new `identity_id` UUID.

## Process frames

1. Start ingestion: `python -m fr_ingest`
2. POST a frame (see [run ingestion API](run-ingestion-api.md))
3. Run the worker: `python -m fr_worker`

For each message the worker:

1. Fetches the object from MinIO (`stage4.worker` audit)
2. Embeds the JPEG and searches pgvector (`stage5.match` audit)
3. Writes `matched: true` with `identity_id` when similarity ≥ `MATCH_MIN_SIMILARITY`, otherwise `matched: false` (unknown)

## Configuration

| Variable | Default | Purpose |
| -------- | ------- | ------- |
| `EMBEDDING_DIM` | `128` | Vector size (must match migration) |
| `EMBEDDING_MODEL_NAME` | `deterministic-v1` | Model tag stored with each embedding |
| `MATCH_MIN_SIMILARITY` | `0.92` | Minimum cosine similarity to accept a match |

Local development uses a **deterministic hash embedder** (no ONNX). Replace with an ONNX/InsightFace model in a later stage without changing topic or S3 contracts.

## Verify

```powershell
.\.venv\Scripts\python -m pytest tests\unit\test_embeddings.py -m unit
.\.venv\Scripts\python -m pytest tests\integration\test_stage5_match.py -m integration
```
