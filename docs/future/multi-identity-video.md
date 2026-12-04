# Multi-identity doorbell video (planned)

Planning document for evolving the current **single-face JPEG** pipeline into **doorbell wake → short video burst → multiple people detected and matched**.

**Phase 1:** `embed_all` + per-face match + `faces` on the result API.

**Phase 2:** optional `visit_id` / `visit_end` on ingest; aggregate all faces across the burst; **one** visit event + **one** notify. Without `visit_id`, behavior stays per-frame primary-face voting.

**Related:** [Design overview](../design-overview.md) · [Architecture](../architecture.md) · [Stage 5 embeddings](../stages/stage-5-embeddings.md) · [Temporal voting](../how-to/temporal-voting.md) · [Feedback and retraining (planned)](feedback-and-retraining.md)

---

## Requirement

The doorbell camera **wakes** and **streams video**. The system must detect and recognize **multiple identities** present in that video (e.g. two known visitors plus an unknown), then notify once for the visit—not once per frame.

---

## Where we are today

| Piece | Behavior |
| ----- | -------- |
| Ingest | One JPEG per `POST /ingest/frame` ([`src/fr_ingest/app.py`](../../src/fr_ingest/app.py)) |
| InsightFace | Embeds the **largest face only** by bbox area ([`insightface_embedder.py`](../../src/fr_core/embeddings/insightface_embedder.py)) |
| Worker | One match per frame; temporal voting is **per device/camera**, not per person |
| Event / notify | Single `matched_identity_id` (or unknown) + log stub |

That fits “one face at the door,” not “group at the porch from a video burst.”

---

## Recommended target architecture

**Keep the backend frame-based; let the doorbell / phone app own the live stream.**

On wake, the edge samples the stream (for example **2–5 fps for 5–15 s**) and POSTs JPEGs (optionally later a short clip). The cloud does **not** ingest RTSP/WebRTC in v1—that needs a separate media stack.

```mermaid
flowchart LR
  cam[Doorbell_cam] --> edge[Edge_app]
  edge -->|JPEG_frames_burst| ingest[fr_ingest]
  ingest --> kafka[Kafka]
  kafka --> worker[fr_worker]
  worker --> detect[Detect_all_faces]
  detect --> track[Track_across_frames]
  track --> match[Match_each_track]
  match --> session[Visit_session_event]
  session --> notify[Notify_once]
```

### Conceptual stages

1. **Wake session** — edge opens a `visit_id` / `session_id` when the doorbell wakes; all frames in that burst share it.
2. **Per-frame multi-face** — detect *all* faces above a min size/quality; embed each (not only largest).
3. **Tracking** — associate faces across frames (IoU / embedding distance / simple SORT-style tracklets) so the same person in frames 1 and 5 is one track.
4. **Match per track** — pgvector search per track (mean or best-quality embedding); vote **per track**, not one global vote for the camera.
5. **Visit event** — one event (or parent visit + child sightings) listing known identities, unknown count, confidences, optional crop keys.
6. **Notify once** — e.g. “Alice and 1 unknown at front door” when the session ends or after consensus / timeout—not one alert per frame.

---

## Repo changes required (when implemented)

| Area | Today | Needed |
| ---- | ----- | ------ |
| Embedder API | `embed() → one vector` | `embed_all() → list[{bbox, embedding, quality}]` |
| Kafka message | One face intent per job | Carry `visit_id`; multi-face results |
| Voting | One window per device/camera | Window **per track** (or per identity within visit) |
| Events schema | Single `matched_identity_id` | Visit with **many** identities / unknowns |
| Ingest | Single frame | Burst API and/or `visit_id` on frame posts |
| Notification | One identity | Summary payload |

---

## Performance and product constraints

- InsightFace on CPU scales with **faces × fps × people** — edge should downsample resolution and fps; backend may process every Nth frame.
- Cap faces per frame (e.g. top 5 by size/quality).
- Ignore tiny/far faces via min bbox area or detector score.
- **Enrollment** stays single-subject (clear one-face photos). Multi-face applies to **probe video**, not gallery enrollment.

---

## Why not full video ingest first

RTSP/WebRTC into the worker needs a media server, long-lived consumers, and different scaling. The existing phone/doorbell path already fits “sample frames and POST,” which reuses ingest, Kafka, MinIO, and pgvector with the least churn.

---

## Phased rollout

| Phase | Goal |
| ----- | ---- |
| **1** | Multi-face on stills — `embed_all` + match all faces in one JPEG; list on result API (no tracking) |
| **2** | Visit / session IDs — edge tags a wake burst; aggregate identities; one notification |
| **3** | Tracking across frames — stable person IDs within a visit |
| **4** | Optional — clip upload, crops in MinIO, real push notify, GPU worker |

---

## Non-goals for v1

- Identifying everyone in a casual group selfie used for **enrollment**
- Continuous 24/7 stream analytics without wake
- Perfect re-ID of people who leave and return minutes later (separate from within-visit tracking)

---

## Status

| Phase | Status |
| ----- | ------ |
| **1** Multi-face stills (`embed_all`, `faces` on result) | Implemented on branch `feature/multi-identity-phase1` |
| **2** Visit / session IDs + one notify | Implemented on branch `feature/multi-identity-phase1` |
| **3** Tracking across frames | Not started |
| **4** Clip / crops / GPU | Not started |