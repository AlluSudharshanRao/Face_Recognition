# Multi-identity doorbell video

Design and status for **doorbell wake → sampled frames / short clip → multiple people matched → one visit notify**.

**How-to:** [Multi-identity visit and video](../how-to/multi-identity-video.md) · [HTTP API](../reference/http-ingestion-api.md)

---

## Requirement

The doorbell camera **wakes** and **streams video**. The system must detect and recognize **multiple identities** present in that video (e.g. two known visitors plus an unknown), then notify once for the visit—not once per frame.

---

## Current behavior

| Piece | Behavior |
| ----- | -------- |
| Ingest | `POST /ingest/frame` (optional `visit_id` / `visit_end`); `POST /ingest/video`; `GET /ingest/visit/{visit_id}` |
| InsightFace probe | Worker uses **`embed_all`** (up to `EMBED_MAX_FACES_PER_FRAME`). Enrollment / register accepts only a photo of one person |
| Without `visit_id` | Multi-face match on the JPEG; every face votes, and each person is reported separately; result includes `faces[]` |
| With `visit_id` | Skip per-frame voting; aggregate faces/tracks in Redis; finalize on `visit_end`, `VISIT_MAX_FRAMES` or `VISIT_IDLE_TIMEOUT_SECONDS` |
| Visit event / notify | One `events` row with `request_id=visit:{first frame request_id}`; payload includes `summary`, `identities`, `possible_identities`, `tracks` |

---

## Architecture

**Keep the backend frame-based; let the doorbell / phone app own the live stream** (or upload a short clip).

```mermaid
flowchart LR
  cam[Doorbell_cam] --> edge[Edge_or_video_upload]
  edge -->|JPEG_burst_or_sampled_clip| ingest[fr_ingest]
  ingest --> kafka[Kafka]
  kafka --> worker[fr_worker]
  worker --> detect[embed_all]
  detect --> track[Visit_tracks]
  track --> session[Visit_event]
  session --> notify[Notify_once]
```

---

## Phased status

| Phase | Goal | Status |
| ----- | ---- | ------ |
| **1** | Multi-face on stills — `embed_all` + `faces` on result | Done |
| **2** | Visit / session IDs — aggregate + one notify | Done |
| **3** | Tracking across frames — stable track IDs (IoU + embedding) | Done |
| **4** | Clip upload | Done (`POST /ingest/video`); crops in MinIO, GPU worker, real push still open |

---

## Remaining work

- SORT-quality tracking (today faces are linked by position and likeness; a person is named on evidence per track)
- [Liveness detection](liveness-detection.md) (a photo of a registered person is recognised as that person)
- Face crops in MinIO on the visit event
- Production push/SMS channels (notify is still a log stub by default)
- GPU worker / higher FPS sampling
- Named Cloudflare tunnels for stable URLs

---

## Non-goals

- Identifying everyone in a casual group selfie used for **enrollment**
- Continuous 24/7 stream analytics without wake
- Perfect re-ID of people who leave and return minutes later
- Ingesting RTSP/WebRTC directly into the worker (use edge sampling or clip upload)
