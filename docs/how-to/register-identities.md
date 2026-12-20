# How to register people (HTTP)

Person registration stores a **reference face** so later doorbell frames can match. The phone/edge app captures photos; this API only accepts a name + JPEG upload. Prefer this over the CLI when testing from another laptop or device.

## Prerequisites

- Docker stack up + migrations applied
- `fr_ingest` running (`python -m fr_ingest`, binds `0.0.0.0:8000`)
- Set `ADMIN_API_TOKEN` in `.env` (required when the API is reachable off-machine)

```env
ADMIN_API_TOKEN=dev-admin-token
```

That token is public, because it is in these docs. Before other devices can reach the API, make your own with `openssl rand -hex 32`.

Restart `fr_ingest` after changing `.env`.

If `ADMIN_API_TOKEN` is empty and `AUTH_MODE=disabled`, registration is open (local-only; do not expose a tunnel in that mode).

You need **1 clear face JPEG**; more photos (up to `IDENTITY_MAX_PHOTOS`) help with glasses, beards and other angles. With InsightFace, the photo must show one person, facing the camera, sharp and close enough (face at least 60 pixels). Smaller faces in the background are fine.

> **Limit:** the system cannot tell a live face from a picture of one. Do not use a match to unlock anything. See [Liveness detection (planned)](../future/liveness-detection.md).

The API always accepts an uploaded JPEG — it does **not** open a camera. For live laptop capture, use the local page below (browser opens the webcam, then POSTs the frame).

## Live capture (laptop camera)

With `fr_ingest` running, open:

```text
http://127.0.0.1:8000/tools/register
```

Enter a display name → **Start camera** → **Capture** → **Register**. No admin token in the UI — the page posts to `POST /tools/register` (same-origin).

**Enablement:** `/tools/register` is on when `AUTH_MODE=disabled` (default local). Set `TOOLS_REGISTER_ENABLED=false` before sharing a tunnel URL, or leave auto-off when `AUTH_MODE=required`. curl/API clients still use `X-Admin-Token` on `/identities/*`.

In a browser the page only works under `localhost`, a local machine name or an IP address, and other websites that send requests to it get `403`. To use it through a tunnel, or behind a proxy that changes the `Host` header, add the public host name to `TRUSTED_HOSTS` and restart.

### Same name, same face

| Name | Face | Result |
| ---- | ---- | ------ |
| new | new | New person |
| known | same person | The photo is **added** to that person |
| known | different | `409 name_in_use` — nothing is changed |
| different | known | `409 face_already_registered` — nothing is changed |

If it really is somebody else (two people called Alex, twins), send `separate_person=true`, or press **This is a different person** on the page. Names are compared without regard to case.

Browsers only allow the camera on **localhost** or **HTTPS** (e.g. Cloudflare Tunnel URL + `/tools/register`). Plain `http://192.168.x.x` often blocks `getUserMedia`.

## Endpoints

| Method | Path | Purpose |
| ------ | ---- | ------- |
| `POST` | `/identities/register` | One-shot: create person + enroll photo |
| `POST` | `/identities` | Create person only (JSON `{"display_name":"Alice"}`) |
| `POST` | `/identities/{id}/enroll` | Add a reference photo (`replace=true` removes the others) |
| `GET` | `/identities` | List people (`?include_inactive=true` optional) |
| `GET` | `/identities/{id}` | Get one |
| `DELETE` | `/identities/{id}` | Stop recognising them and delete their face data (`?erase=true` removes everything) |

Auth (all routes): `X-Admin-Token: <ADMIN_API_TOKEN>` or `Authorization: Bearer <ADMIN_API_TOKEN>`.

Full field/error details: [HTTP ingestion API](../reference/http-ingestion-api.md#identity-registration).

## Local register (this machine)

**Windows:**

```powershell
curl.exe -X POST "http://127.0.0.1:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@C:\path\to\alice.jpg;type=image/jpeg"
```

**Mac / Linux:**

```bash
curl -X POST "http://127.0.0.1:8000/identities/register" \
  -H "X-Admin-Token: dev-admin-token" \
  -F "display_name=Alice" \
  -F "frame=@/path/to/alice.jpg;type=image/jpeg"
```

**Response `201`:**

```json
{
  "ok": true,
  "status": "active",
  "created": true,
  "identity_id": "...",
  "display_name": "Alice",
  "model_name": "deterministic-v1",
  "embedding_dim": 512,
  "photo_count": 1
}
```

**List:**

```powershell
curl.exe -s -H "X-Admin-Token: dev-admin-token" "http://127.0.0.1:8000/identities"
```

## Expose for another device (terminal testing)

The registration API is part of `fr_ingest`. Point the other device at the same host that serves `/ingest/frame`.

### Same Wi‑Fi (LAN)

Ingest listens on all interfaces. From the other laptop (replace IP with this machine’s Wi‑Fi address, e.g. `ipconfig` → IPv4):

```bash
curl -s -H "X-Admin-Token: dev-admin-token" "http://192.168.1.21:8000/identities"

curl -X POST "http://192.168.1.21:8000/identities/register" \
  -H "X-Admin-Token: dev-admin-token" \
  -F "display_name=Alice" \
  -F "frame=@/path/to/alice.jpg;type=image/jpeg"
```

If the other device cannot connect, allow inbound TCP **8000** in Windows Firewall (Admin PowerShell):

```powershell
netsh advfirewall firewall add rule name="FR Ingest API 8000" dir=in action=allow protocol=TCP localport=8000 profile=private,domain
```

### Remote (Cloudflare quick tunnel)

On the Windows host (with ingest already running):

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Copy the printed `https://….trycloudflare.com` URL. Quick tunnels get a **new URL** on each restart and may hit rate limits if restarted often.

From any other device:

```bash
BASE="https://YOUR-SUBDOMAIN.trycloudflare.com"
TOKEN="your own ADMIN_API_TOKEN"

curl -s -H "X-Admin-Token: $TOKEN" "$BASE/healthz"
curl -s -H "X-Admin-Token: $TOKEN" "$BASE/identities"

curl -X POST "$BASE/identities/register" \
  -H "X-Admin-Token: $TOKEN" \
  -F "display_name=Alice" \
  -F "frame=@/path/to/alice.jpg;type=image/jpeg"
```

Never expose a tunnel without an `ADMIN_API_TOKEN` of your own: everybody knows the one in the examples.

## Delete a person

```bash
curl -X DELETE -H "X-Admin-Token: $TOKEN" "$BASE/identities/ID"
curl -X DELETE -H "X-Admin-Token: $TOKEN" "$BASE/identities/ID?erase=true"
```

Both **cannot be undone**.

| | Without `erase` | With `erase=true` |
| --- | --- | --- |
| Recognised from now on | no | no |
| Face data | deleted | deleted |
| Name in events, notifications and the audit log | kept | replaced by `erased person` |
| Photos that show them | kept until `FRAME_RETENTION_DAYS` | deleted, with all photos of their visits, also if others are in them |

A person who was already deleted can still be erased with the same call. If erasing answers `502`, they are no longer recognised, but something is left: send it again.

A visit that only *possibly* showed them belongs to somebody else: there, just the frames that matched them are deleted.

Erasing only finds photos in which the person was recognised. Other photos of them expire after `FRAME_RETENTION_DAYS`. It does not reach log files, database backups, or MLflow runs made by older versions, which contain the name and the photo.

## Then recognize

With `fr_worker` running:

```powershell
curl.exe -X POST "http://127.0.0.1:8000/ingest/frame" `
  -F "device_id=doorbell-01" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "wait_seconds=15" `
  -F "frame=@C:\path\to\probe.jpg;type=image/jpeg"
```

Look for `matched` / `display_name` in the response (per-frame match, not the multi-frame voting event). Or poll `GET /ingest/result/{request_id}`.

## CLI alternative

```powershell
.\.venv\Scripts\python -m fr_core.enroll --name "Alice" --image .\alice.jpg
```

## Related

- [Enroll and match](enroll-and-match.md) — backends, thresholds, CLI
- [HTTP ingestion API](../reference/http-ingestion-api.md)
- [Run ingestion API](run-ingestion-api.md)
