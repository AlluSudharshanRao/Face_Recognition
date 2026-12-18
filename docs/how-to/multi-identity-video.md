# Multi-identity visit and video

Recognize **multiple people** from a doorbell wake burst (JPEG frames) or a short **video clip**, then emit **one visit event** and **one notification**.

**Related:** [HTTP ingestion API](../reference/http-ingestion-api.md) · [Design note](../future/multi-identity-video.md) · [Register identities](register-identities.md) · [Temporal voting](temporal-voting.md)

## Prerequisites

- Local stack up (Postgres, Redis, MinIO, Redpanda) — [run local stack](run-local-stack.md)
- `fr_ingest` and `fr_worker` running with `EMBEDDING_BACKEND=insightface` for real faces
- Optional ML deps for video decode: `pip install -e ".[ml]"` (OpenCV)

## Paths

| Mode | When to use |
| ---- | ----------- |
| Single JPEG | One snapshot; every face counts; top-level match = largest recognised face |
| Visit burst | Several JPEGs share `visit_id`; set `visit_end=true` on the last frame |
| Video clip | `POST /ingest/video` samples the file into a visit automatically |

Without `visit_id`, the worker still uses **temporal voting** (Stage 6). With `visit_id`, voting is skipped and faces aggregate until finalize.

## Visit burst (JPEG frames)

```powershell
# Frame 1
curl.exe -s -X POST "http://127.0.0.1:8001/ingest/frame" `
  -F "device_id=doorbell-01" -F "camera_name=front" -F "timestamp_ms=1710000004000" `
  -F "visit_id=wake-demo-1" -F "visit_end=false" -F "wait_seconds=30" `
  -F "frame=@.\person_a.jpg;type=image/jpeg"

# Last frame — finalizes visit
curl.exe -s -X POST "http://127.0.0.1:8001/ingest/frame" `
  -F "device_id=doorbell-01" -F "camera_name=front" -F "timestamp_ms=1710000005000" `
  -F "visit_id=wake-demo-1" -F "visit_end=true" -F "wait_seconds=30" `
  -F "frame=@.\group.jpg;type=image/jpeg"

curl.exe -s "http://127.0.0.1:8001/ingest/visit/wake-demo-1"
```

Expect `"status":"finalized"` with `summary`, `identities`, and `tracks`.

### When a visit gets a name

A person is named only if they were recognised in at least `VISIT_MIN_MATCHES` frames, and in a fair share of the frames in which that face was followed (30%; more than half if it matched only once). One lucky match among many frames of a stranger is reported as `1 unknown (possibly Alice)`, and Alice is listed in `possible_identities`, not in `identities`. Everybody else is counted as unknown, also when a registered person is with them: `Alice and 1 unknown at front`.

## Video clip

```powershell
curl.exe -s -X POST "http://127.0.0.1:8001/ingest/video" `
  -F "device_id=doorbell-01" -F "camera_name=front" -F "timestamp_ms=1710000006000" `
  -F "wait_seconds=120" `
  -F "video=@.\clip.mp4;type=video/mp4"
```

The server samples the whole clip at `VIDEO_SAMPLE_FPS`, assigns a `visit_id` (or uses yours), and sets `visit_end` on the last frame. A clip that would need more than `VIDEO_MAX_FRAMES` frames is sampled less often instead of being cut off; `sampled_every_seconds` in the response shows the result. Somebody who is visible for a shorter time than that can be missed, so split very long recordings or raise `VIDEO_MAX_FRAMES` (and `VISIT_MAX_FRAMES`, which also limits it).

If the file is damaged, the readable part is processed and the response has a `warning`.

## Cloudflare Tunnel (remote test)

1. Keep Docker + ingest + worker running on the host.
2. `cloudflared tunnel --url http://127.0.0.1:8001`
3. Use the printed `https://….trycloudflare.com` base URL in the curls above.

Before exposing publicly: set a strong `ADMIN_API_TOKEN`, prefer `AUTH_MODE=required` for device ingest, and set `TOOLS_REGISTER_ENABLED=false` unless you intend open enroll (which then also needs the tunnel's host name in `TRUSTED_HOSTS`).

## Config knobs

See [Configuration](../configuration.md): `EMBED_MAX_FACES_PER_FRAME`, `VISIT_*`, `VIDEO_*`, `VISIT_TRACK_*`.
