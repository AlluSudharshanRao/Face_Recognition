# Feedback and retraining loops (planned)

This document describes **what exists today**, **what is not implemented**, and a **proposed path** for human feedback and model improvement. Stages 0–8 cover ingest → match → vote → notify only; improvement loops are a follow-on effort.

**Related:** [Design overview](../design-overview.md) (improvement path), [Stage 2 — database](../stages/stage-2-database.md) (`feedback` table), [Implementation roadmap](../implementation-roadmap.md).

---

## Current state (as of Stages 0–8)

### Implemented

| Capability | Location |
| ---------- | -------- |
| Runtime pipeline | `fr_ingest` → Kafka → `fr_worker` (fetch, match, vote, notify) |
| Manual enrollment | `POST /identities/register` or `python -m fr_core.enroll` → `identities` + `identity_embeddings` |
| Stub embedder | `fr_core.embeddings` — deterministic vectors for local/CI (not production ML) |
| **`feedback` table + ORM** | Migration `20260514_0001`, model `Feedback` in `src/fr_core/db/models.py` |

### Not implemented

| Capability | Status |
| ---------- | ------ |
| HTTP/API to submit feedback | Missing |
| Mobile or admin UI for corrections | Missing |
| Worker or batch job that reads `feedback` | Missing |
| Automatic re-embedding after confirm/reject | Missing |
| Threshold tuning from feedback aggregates | Missing |
| Offline dataset export for training | Missing |
| Model training / ONNX deploy pipeline | Missing |
| Feedback-driven notification or event correction | Missing |

There is **no closed loop**: correcting a wrong match today requires manual steps (e.g. re-enroll, adjust env thresholds), not application workflows.

---

## Schema already in place

### `feedback` table

| Column | Type | Notes |
| ------ | ---- | ----- |
| `id` | UUID | Primary key |
| `event_id` | UUID FK → `events` | Optional; which committed event is being reviewed |
| `identity_id` | UUID FK → `identities` | Optional; corrected or confirmed identity |
| `feedback_type` | enum | See below |
| `actor` | string | Who submitted (user id, email, device owner) |
| `notes` | text | Free-form comment |
| `payload_json` | JSONB | Extensibility (crop refs, scores, client metadata) |
| `created_at` | timestamptz | Audit |

Indexes: `(event_id, created_at)`, `(identity_id, created_at)`.

### `feedback_type` values (Postgres enum)

Defined in `FeedbackType` (`src/fr_core/db/models.py`):

| Value | Intended use |
| ----- | ------------- |
| `confirm_match` | System matched identity X; user agrees |
| `reject_match` | System matched identity X; user says wrong person |
| `label_unknown` | System said unknown; user assigns correct identity |
| `ignore` | False alarm / not relevant; no identity change |

No code path writes these rows yet.

---

## Target improvement loop (product intent)

From the design overview — **improvement path**:

1. Homeowner (or operator) reviews an **event** (and optional crop image).
2. User submits **feedback** (confirm, reject, label unknown, ignore).
3. System **persists** `feedback` and links it to `event_id` / `identity_id`.
4. A **background process** applies policy:
   - **Lightweight (Phase A):** update embeddings, adjust per-device thresholds, suppress bad matches.
   - **Heavy (Phase B):** export training set, retrain or fine-tune model, deploy new artifact to `S3_BUCKET_MODELS`.

```mermaid
flowchart LR
  event[Committed event] --> ui[Review UI or API]
  ui --> fb[(feedback table)]
  fb --> job[Feedback processor job]
  job --> embed[Re-embed / enroll update]
  job --> thresh[Threshold / cooldown tuning]
  job --> export[Training dataset export]
  export --> train[Offline retrain]
  train --> deploy[Deploy model artifact]
  deploy --> worker[fr_worker uses new model]
```

---

## Proposed implementation stages

These are **not** in the current roadmap gates; treat them as Stages 9+ (names are suggestions).

### Stage 9 — Feedback ingestion API

**Goal:** Persist human corrections with validation and auth.

| Deliverable | Detail |
| ----------- | ------ |
| API | e.g. `POST /feedback` or `POST /events/{event_id}/feedback` on a small service or extension to `fr_ingest` |
| Auth | Same JWT model as ingestion (`AUTH_MODE`) or separate operator role |
| Validation | `event_id` exists; `feedback_type` consistent with payload (e.g. `reject_match` requires `identity_id` or new identity hint) |
| Idempotency | Optional: one active feedback per `(event_id, actor, feedback_type)` or versioned rows |
| Audit | `audit_log` stage e.g. `stage9.feedback` |

**Gate:** Integration test inserts feedback; row visible in Postgres; unauthorized requests rejected.

**Out of scope for 9:** automatic embedding updates.

---

### Stage 10 — Feedback processor (re-embedding loop)

**Goal:** Apply feedback without full model retrain.

| Action | On `confirm_match` | On `reject_match` | On `label_unknown` |
| ------ | ------------------ | ----------------- | ------------------- |
| Embeddings | Optional: add event crop to gallery for identity | Remove or down-rank bad embedding; optional negative pair | Enroll or add embedding for labeled identity |
| Events | No change | Flag event `recognition_status` or metadata | Link event to new `matched_identity_id` (policy decision) |
| Matching | — | Raise threshold temporarily for camera (optional) | — |

| Deliverable | Detail |
| ----------- | ------ |
| Job | CLI or Kafka consumer on topic `feedback.submitted` (new) or cron batch |
| S3 | Read raw/crop from `events.raw_s3_key` / future `crop_s3_key` |
| pgvector | Insert/update/delete rows in `identity_embeddings` with `model_name` discipline |
| Settings | `FEEDBACK_AUTO_APPLY=true`, `FEEDBACK_MIN_CONFIDENCE`, etc. |

**Gate:** After `reject_match` on a false positive, same frame re-ingested does not match wrong identity above threshold.

**Depends on:** Real or stub embedder contract stable (`EMBEDDING_MODEL_NAME`, vector dimension).

---

### Stage 11 — Metrics and threshold tuning

**Goal:** Use aggregated feedback to tune runtime parameters (no neural retrain).

| Input | Output |
| ----- | ------ |
| Feedback counts per `device_id` / `camera_name` | Adjust `MATCH_MIN_SIMILARITY` per camera (config table or Redis) |
| High `ignore` rate | Widen cooldown or reduce notification noise |
| Confusion pairs (reject A, label B) | Operator report; optional blocklist |

**Gate:** Documented SQL or admin endpoint reports false-positive rate; one tunable parameter changes behavior in integration test.

---

### Stage 12 — Training export and retraining pipeline

**Goal:** Offline loop for production-quality models (ONNX / InsightFace-class).

| Deliverable | Detail |
| ----------- | ------ |
| Export | Job writes manifest + images to `S3_BUCKET_MODELS` or separate training bucket (labels from `feedback` + confirmed events) |
| Train | Out-of-repo or `ml/` package: train script, versioned artifacts |
| Deploy | New `EMBEDDING_MODEL_NAME`; worker loads ONNX from `s3://.../models/{name}/` |
| Migration | Alembic only if embedding dimension changes (avoid if possible) |
| Rollback | Keep previous model version; blue/green by env |

**Gate:** New model version improves held-out accuracy on exported set; worker can switch model via env only.

---

## Suggested wire contracts (future)

### Feedback submission (example)

```http
POST /events/{event_id}/feedback
Content-Type: application/json
Authorization: Bearer <JWT>

{
  "feedback_type": "reject_match",
  "identity_id": null,
  "notes": "This is a delivery driver, not a household member",
  "payload_json": { "client": "mobile-app", "version": "1.0" }
}
```

**Response:** `201` with `{ "feedback_id": "<uuid>" }`.

### Optional Kafka message (if async processing)

Topic: `feedback.submitted` (name TBD — keep consistent local/cloud).

```json
{
  "feedback_id": "uuid",
  "event_id": "uuid",
  "feedback_type": "label_unknown",
  "identity_id": "uuid",
  "actor": "user@example.com",
  "created_at_ms": 1710000000000
}
```

---

## Configuration placeholders (future)

Add to `AppSettings` when implementing (names are proposals):

| Variable | Purpose |
| -------- | ------- |
| `FEEDBACK_AUTO_APPLY` | If true, Stage 10 job updates embeddings without manual approval |
| `FEEDBACK_TOPIC` | Kafka topic for async feedback processing |
| `TRAINING_EXPORT_BUCKET` | S3 prefix for exported datasets |
| `MODEL_ARTIFACT_PREFIX` | S3 path for deployed ONNX / weights |

Do not add these to `.env.example` until Stage 9+ is implemented.

---

## Security and privacy

- Feedback may contain **PII** (who was at the door). Treat `feedback` like `events`: access control, retention policy, export restrictions.
- Only **authenticated** operators should submit feedback in production.
- Retraining exports must respect **consent** and regional rules; document retention in product spec (`docs/references/`).

---

## Testing strategy (when built)

| Layer | Tests |
| ----- | ----- |
| Unit | Feedback validation rules; embedding update helpers |
| Integration | POST feedback → row in DB → processor updates `identity_embeddings` |
| E2E | Wrong match → user rejects → re-upload same person → correct or unknown |

Extend `fr_e2e` or add `tests/integration/test_stage9_feedback.py` following existing stage patterns.

---

## Manual workaround today (until Stages 9+)

| Problem | Workaround |
| ------- | ---------- |
| Wrong person matched | Re-enroll correct person; use unique test images in dev DB |
| Unknown should be known | `python -m fr_core.enroll --name "..." --image path.jpg` |
| Threshold too loose/tight | Set `MATCH_MIN_SIMILARITY` in `.env` and restart worker |
| No UI for corrections | SQL insert into `feedback` for experiments only (no processor) |

Example experimental insert (no processor consumes it):

```sql
INSERT INTO feedback (id, event_id, feedback_type, notes)
VALUES (
  gen_random_uuid(),
  '<event-uuid>',
  'reject_match',
  'manual test row'
);
```

---

## Checklist for implementers

- [ ] Read `Feedback` / `FeedbackType` in `src/fr_core/db/models.py`
- [ ] Confirm product rules for correcting `events` vs append-only audit
- [ ] Decide sync API vs Kafka-async for feedback processing
- [ ] Plan embedding dimension and `model_name` versioning before retrain
- [ ] Update [implementation roadmap](../implementation-roadmap.md) when a stage ships
- [ ] Add how-to and stage page when API exists

---

## References

| Resource | Path |
| -------- | ---- |
| ORM models | `src/fr_core/db/models.py` |
| Initial migration | `alembic/versions/20260514_0001_stage2_initial_schema.py` |
| Enroll CLI (manual gallery) | `src/fr_core/enroll.py`, [enroll and match](../how-to/enroll-and-match.md) |
| Product specs | [references/README.md](../references/README.md) |
