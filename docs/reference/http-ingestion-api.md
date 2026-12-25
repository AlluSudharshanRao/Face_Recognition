# HTTP ingestion API reference

Service: **`fr_ingest`** (FastAPI). Default base URL: `http://localhost:8000` (binds `0.0.0.0:8000`).

Also reachable over LAN (`http://<host-lan-ip>:8000`) or a Cloudflare quick tunnel (`https://….trycloudflare.com`) — see [Register identities](../how-to/register-identities.md#expose-for-another-device-terminal-testing).

## Refused requests

| Status | When |
| ------ | ---- |
| `403` | The request was sent by another website in somebody's browser, or a browser uses a host name that is not in `TRUSTED_HOSTS` while no sign-in is needed |
| `413` | The body is larger than `INGEST_MAX_UPLOAD_BYTES` (videos: `VIDEO_MAX_UPLOAD_BYTES`) plus 1 MiB for the form. It is refused while it arrives |
| `429` | Too many requests from one address, photos from one device, or wrong admin tokens. `Retry-After` says how many seconds to wait; send the photo again then ([request limits](../configuration.md#request-limits)) |

## Endpoints

### Identity registration

Operator APIs to create known people and store a reference face embedding. How-to: [Register identities](../how-to/register-identities.md).

All `/identities*` routes require admin auth when `ADMIN_API_TOKEN` is set:

| Header | Value |
| ------ | ----- |
| `X-Admin-Token` | `ADMIN_API_TOKEN` |
| or `Authorization` | `Bearer <ADMIN_API_TOKEN>` |

If `ADMIN_API_TOKEN` is empty and `AUTH_MODE=disabled`, these routes are open (local only).

| Method | Path | Body | Success |
| ------ | ---- | ---- | ------- |
| `POST` | `/identities/register` | multipart: `display_name`, `frame` (JPEG), optional `separate_person` | `201` create + enroll, or add a photo (`created: false`) |
| `POST` | `/identities` | JSON `{"display_name":"Alice"}` | `201` create only |
| `POST` | `/identities/{id}/enroll` | multipart: `frame` (JPEG), optional `replace`, `allow_mismatch` | `200` add a photo |
| `GET` | `/identities` | — | `200` list (`?include_inactive=true`) |
| `GET` | `/identities/{id}` | — | `200` one person |
| `DELETE` | `/identities/{id}` | — | `200`; deletes their face data. `?erase=true` also deletes their photos and removes their name from the history |

**`POST /identities/register` response `201`:**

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

Registering never replaces a photo. If the name and the face both belong to a known person, the photo is added to that person. If only one of them does, the answer is `409`:

```json
{
  "detail": {
    "code": "name_in_use",
    "message": "another person is already registered as Alice, with a different face",
    "identity_id": "...",
    "display_name": "Alice"
  }
}
```

| `code` | Meaning | What to do |
| ------ | ------- | ---------- |
| `name_in_use` | Somebody with this name has a different face | `separate_person=true` for a second person with this name, or `/enroll` with `allow_mismatch=true` if it is the same person |
| `face_already_registered` | This face belongs to another registered person | Check the name; `separate_person=true` on register or `allow_mismatch=true` on enroll if they only look alike |
| `face_mismatch` | Enroll: the photo does not look like this person | `allow_mismatch=true`, or `replace=true` to start over |
| `too_many_photos` | The person has `IDENTITY_MAX_PHOTOS` photos | `replace=true` removes the others |
| `identity_inactive` | Enroll: the person was deleted | Register them again |

| Status | When |
| ------ | ---- |
| `401` | Missing/wrong admin token |
| `429` | Too many wrong admin tokens from this address; the right one is refused too until `Retry-After` has passed |
| `415` | Invalid JPEG |
| `422` | Empty name, no face detected, or a photo that is unsuitable as a reference: several people, face too small, blurry, or turned away (InsightFace) |
| `404` | Unknown `identity_id` on get/enroll/delete |
| `409` | The photo or name could mix up two people (see the codes above) |

Example:

```powershell
curl.exe -X POST "http://localhost:8000/identities/register" `
  -H "X-Admin-Token: dev-admin-token" `
  -F "display_name=Alice" `
  -F "frame=@C:\photos\alice.jpg;type=image/jpeg"
```

### `GET` / `POST /tools/register`

Laptop webcam page + same-origin enroll submit. Gated by `TOOLS_REGISTER_ENABLED` (auto-on only when `AUTH_MODE=disabled`). How-to: [Register identities](../how-to/register-identities.md#live-capture-laptop-camera).

### Dashboard

`GET /dashboard` is a web page for people; see [use the dashboard](../how-to/use-the-dashboard.md). Its own requests need the admin token, like `/identities`, and are not meant for cameras or other programs:

| Request | Does |
| ------- | ---- |
| `POST /dashboard/api/photo` (`frame`, `save`) | Sends the photo as camera `dashboard`, as a visit of one photo (its `visit_id` starts with `photo-`), and waits up to 30 s. Answers like `GET /ingest/result`, plus `saved: true` and `timing_ms` with `upload`, `recognition` and `total`. With `save=false` it is only recognised, as by `POST /dashboard/api/live`: nothing is stored, `request_id` is null and `saved` false |
| `GET /dashboard/api/photo/{request_id}` | The result of a photo that took longer |
| `POST /dashboard/api/video` (`video`) | Sends the clip as camera `dashboard`; answers `202` like `POST /ingest/video`, plus `timing_ms.upload` |
| `GET /dashboard/api/video/{visit_id}?request_id=` | The visit, or `pending` with `frames_done` |
| `GET /dashboard/api/overview?since=&hours=24` | Counts from `since` for `hours` (1 to 744): `totals` (`visits`, `known_visits`, `stranger_visits`, `strangers`, `people_seen`, `people_registered`), `hours` with `known` and `strangers` visits per hour, the `latest` 8 events, and `photo_days` |
| `GET /dashboard/api/events?limit=50&offset=0` | Events, newest first by the camera's time. Filters: `identity_id`, `camera`, `who` (`all`, `known`, `strangers`), `group` (visits of somebody now in that group, by its key), `thing` (visits with things: `any`, a category such as `animal`, or a kind such as `dog`), `hidden=true` (also the visits of nobody but people in hidden groups, which are left out otherwise), `since`, `until`, `source` (`camera`, `photo` for Check a photo, `video` for Check a video, `live` for the live view recorded), and `new_only=true` to leave out events marked as reviewed. `limit` is 1 to 200. Each row has its `source`, and lists `people` (with `similarity` and `rejected`), `strangers`, `unclear`, `has_photo` and `ignored` |
| `GET /dashboard/api/events.csv` | The same filters as a CSV file, at most 10,000 rows. Cells that start with `=`, `+`, `-`, `@`, tab or carriage return get a `'` in front |
| `GET /dashboard/api/cameras` | The camera names in the events |
| `GET /dashboard/api/things` | The kinds of things seen so far (`kinds`: `kind`, `category`, `name`, `category_name`, `visits`) and the 12 `categories`: for Activity's filter. Each event of `GET /dashboard/api/events` has its `things`, and `events.csv` a last column *animals and things* |
| `GET /dashboard/api/people` (optional `search`, `group`, `sort`, `limit` 1–500, `offset`) | Active people by name, with `photos`, `registered_at`, `visits`, `first_seen` and `last_seen`. Events marked wrong for a person do not count. `search` keeps those whose name holds it, ignoring capitals. `group` keeps the people in that group, or with `_none` those in none. `sort` is `name` (the default), `recent` (seen most recently first, never seen last), `visits` (most first) or `added` (newest first). With `limit`, one page; without it, everybody (6 MB with 20,000 people). `X-Total-Count` says how many match |
| `GET /dashboard/api/events/{event_id}` | One event, as in the list; `404` when there is none |
| `GET /dashboard/api/events/{event_id}/photo?size=full` | The event's photo as JPEG; `size=small` is at most 480 pixels on its longest side. `404` when the photo was deleted, `503` when storage cannot be reached |
| `GET /dashboard/api/events/{event_id}/faces` | The faces in the photo, recognised again now against today's people, as in `POST /dashboard/api/live` |
| `POST /dashboard/api/events/{event_id}/register` (`box`, and `display_name` or `identity_id`) | Like `POST /dashboard/api/live/register`, with the face taken from the event's photo. If the face is an unknown visitor of the event, the event is named too: `visit` says `named` (with the `track_id`) or why not (`reason`). `others` lists up to 30 other events with an unknown visitor whose face is like it, as event rows with `track_id`, `similarity` and `likely` (at least `match_min_similarity`, also returned) |
| `POST /dashboard/api/people/{identity_id}/visits` (JSON `{"visits": [{"event_id", "track_id"}]}`, 1 to 30) | Names this person at those events, as listed in `others`: the event's `identities`, unknown count, status and summary change as if the camera had known them, its kept faces become theirs, and `label_unknown` feedback is saved. A face that is no longer unknown is left as it is. Answers `named` and, for each event, `named` or `reason`. `404` when the person is not registered |
| `PUT` / `DELETE /dashboard/api/events/{event_id}/wrong/{identity_id}` | Marks (or unmarks) that the person was not at the event. Saved as `reject_match` feedback; `422` when the person was not named at the event |
| `PUT` / `DELETE /dashboard/api/events/{event_id}/done` | Marks (or unmarks) the event as reviewed. Saved as `ignore` feedback |
| `PUT /dashboard/api/people/{identity_id}/groups` (JSON `{"groups": ["blocked", "g-1a2b3c4d5e"]}`) | Puts the person in these groups, and takes them out of the others; `[]` for none. Answers their `groups`, the most urgent first, and `group`, the first of them or `null`. `422` for a group that does not exist. Each person in an event row has their current `groups` and `group` |
| `PUT /dashboard/api/people/{identity_id}/groups/{key}`, `DELETE` the same | Puts the person in one group too, or takes them out of it; their other groups stay, so a change made meanwhile on another screen is kept. Answers as above; `422` for a group that does not exist |
| `PUT /dashboard/api/people/{identity_id}/group` (JSON `{"group": "blocked"}`) | The same with one group, or none with `null`: the person's other groups are removed |
| `GET /dashboard/api/groups` | Every group, the most urgent first: `key`, `name`, `position`, `popup`, `sound`, `send`, `hidden`, `built_in`, `first` (Blocked) and `members` (active people in it) |
| `POST /dashboard/api/groups` (JSON `{"name": "Family", "hidden": true}`) | Adds a group at the end; `popup`, `sound`, `send` and `hidden` are off if left out. `201` with every group. `422` for a name already used (case does not count), a wrong value or a 51st group |
| `PATCH /dashboard/api/groups/{key}` (JSON with any of `name`, `popup`, `sound`, `send`, `hidden`, `position`) | Changes a group. `position` 1 is just after Blocked, which cannot move or be hidden (`422`). Answers every group; `404` for a group that does not exist |
| `DELETE /dashboard/api/groups/{key}` | Deletes a group; its people stay in their other groups. Blocked cannot be deleted (`422`). Answers every group |
| `GET /dashboard/api/people/{identity_id}/photo` | The face photo kept from their first registration photo, at most 256 pixels. `404` when none is kept |
| `GET /dashboard/api/alerts?since=&limit=50` | Events saved after `since` that the alert rules show as a pop-up, newest first, with `categories` (as when the alert was made) and `sound`. `now` is the server's time, for the next ask. `alert_by` says whether people or things asked for the pop-up (`people` when both did), and `thing_alerts` lists the things that did |
| `GET /dashboard/api/settings` | The settings in force (`alerts`: the rules of each group by key and of `known` and `unknown`; `thing_alerts`: the rules of animals and things, by `categories` and by `kinds`, and `thing_catalogue`, the 12 categories with their kinds; `groups`, as `GET /dashboard/api/groups` gives them; `match_min_similarity`, `frame_retention_days`), their `limits`, the server's own values (`environment`) and those only the environment sets (`fixed`) |
| `PUT /dashboard/api/settings` (JSON) | Changes some of them; the others stay. `422` for an unknown setting or a value out of range. `thing_alerts` changes rules of animals and things, for example `{"categories": {"animal": {"sound": true}}, "kinds": {"car": {"ignore": true, "popup": false, "sound": false, "send": false}}}`: a kind needs all four, or `null` to follow its category again. A new `frame_retention_days` is given to the photo storage first: `503` and nothing changed when it cannot be reached |
| `DELETE /dashboard/api/settings` | Removes the changes: the environment's values and the default alert rules apply again |
| `POST /dashboard/api/sign-in` (JSON `username`, `password`) | Sets the session cookie `fr_session` (HttpOnly, SameSite=Strict, Secure over HTTPS) and returns who signed in. `401` for a wrong name or password, the same for both; wrong ones count towards `RATE_LIMIT_ADMIN_FAILURES` |
| `POST /dashboard/api/sign-out` | Ends the session |
| `GET /dashboard/api/me` | Who is signed in: `username`, `display_name`, `role`, `via` (`account` or `access key`), `must_change_password` |
| `POST /dashboard/api/me/password` (JSON `current_password`, `new_password`) | Until this is done, an account with a first password gets `403 choose a new password first` for everything else |
| `GET` / `POST /dashboard/api/users`, `PATCH /dashboard/api/users/{user_id}`, `POST /dashboard/api/users/{user_id}/password` | Administrators: list and add accounts (`username`, `display_name`, `role`, first `password`); change `display_name`, `role` or `active`; give a new first password. The last active administrator cannot be removed. A changed role or switched-off account is signed out |
| `GET /dashboard/api/access-log?actor=&since=&until=&changes_only=&limit=100&offset=0` | Administrators: who did what, newest first |
| `GET` / `POST /dashboard/api/people/{identity_id}/consent` | The consent record; add an entry (JSON `action` `given` or `withdrawn`, `method` `written`/`digital`/`verbal`/`other`, needed for `given`, `purpose`, `notes`). `withdrawn` removes the person, as `DELETE /identities/{id}?erase=true` |
| `GET /dashboard/api/people/consent-missing` | How many active people have no consent given recorded |
| `POST /dashboard/api/search` (multipart `frame`, JPEG or PNG) | The largest face: the `people` it looks like and the `events` with a face like it, each with `similarity` and `likely` (at least `match_min_similarity`). Shown down to 0.1 below that, and at least 0.2. With `filtered=true`, only among the events that the filters of `GET /dashboard/api/events` (the same query parameters) show |
| `GET /dashboard/api/people/{identity_id}` | One registered person, as in `GET /dashboard/api/people`, with `cameras`: the three cameras that saw them most, with their `visits`. `404` when there is none |
| `POST /dashboard/api/people/import` (multipart `archive`, `consent_method`, `consent_confirmed=true`, optional `group`) | People from a ZIP: a folder per person or photos named after them. At most 500 photos and 200 MB. Answers `totals`, each person's `photos_added` and `problems`, and the files `skipped` |

Roles: everything needs **viewer**, except checking photos and videos, recording the live view, adding people and photos, groups, consent, corrections, search, import and `events.csv`, which need **operator**, and changing settings, accounts, the access record and `DELETE /identities/{id}`, which need **admin**. The same applies to `/identities`: reading needs viewer, adding operator, removing admin. `ADMIN_API_TOKEN` (as `X-Admin-Token` or `Authorization: Bearer`) counts as an admin called `access key`, for programs.

Changes, and requests that show photos or many visits, are added to the access record with who made them.
| `POST /dashboard/api/live` (`frame`, optional `viewer`: the same id for every picture of one live view, at most 64 characters) | Who is in the picture, recognised at once by the API. Keeps nothing. Answers `faces` (as in `GET /ingest/result`), `things` (likewise, without ignored kinds), `min_similarity`, `timing_ms` with `faces`, `names` and `total`, and `next_in_ms`: how long to wait before the next picture, this viewer's share of `LIVE_VIEW_PICTURES_PER_SECOND`. `503` with `Retry-After` when the second's pictures are taken or two are being recognised (`busy`), or while the cameras' photos are more than `LIVE_VIEW_CAMERA_DELAY_SECONDS` late (`cameras`) |
| `POST /dashboard/api/live/record` (`frame`) | Sends the picture as camera `dashboard-live` ("Live view"), like `POST /ingest/frame` without waiting. Answers `202` with `request_id` and `camera_name`. The page sends at most one a second, only with a face, an animal or a thing in view |
| `POST /dashboard/api/live/register` (`frame`, `box`, and `display_name` or `identity_id`) | Registers the face at `box` (`x1,y1,x2,y2`, as in `faces`) as somebody new, or adds it to `identity_id`. `separate_person=true` as in `POST /identities/register`. `422` when the face is not found there or is not good enough, `409` when it belongs to somebody else |

`DASHBOARD_ENABLED=false` answers all of them with `404`.

### `GET /healthz`

Whether everything needed to accept and recognise frames works. Needs no sign-in, and repeats its last answer for 5 seconds.

**Response:**

```json
{
  "status": "ok",
  "checks": { "database": "ok", "redis": "ok", "queue": "ok", "storage": "ok", "worker": "ok" }
}
```

| `status` | HTTP | Meaning |
| -------- | ---- | ------- |
| `ok` | `200` | Everything works |
| `degraded` | `200` | Photos are accepted and wait in the queue, but no worker recognises them |
| `unavailable` | `503` | Photos cannot be accepted |

A check is `ok` or `failed`; the reason is in the service's log. The worker counts as failed when it has shown no sign of life for 60 seconds. A monitoring service that only looks at the HTTP code does not notice that; let it look for `"status":"ok"`.

### `GET /ingest/result/{request_id}`

Poll the worker match outcome for a frame that was already accepted. Uses the same JWT gate as `POST /ingest/frame` when `AUTH_MODE=required`. With a token that has a `device_id` claim, frames of other devices look `pending`.

**Response `200`:**

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "match_status": "matched",
  "matched": true,
  "identity_id": "...",
  "display_name": "Alice",
  "similarity": 0.95,
  "no_face": false,
  "model_name": "deterministic-v1",
  "min_similarity": 0.4,
  "face_count": 2,
  "unknown_count": 1,
  "unclear_count": 0,
  "things": [
    { "kind": "dog", "category": "animal", "confidence": 0.874, "bbox": [300.0, 180.0, 460.0, 330.0], "name": "Dog", "category_name": "Animals" }
  ],
  "faces": [
    {
      "bbox": [10.0, 20.0, 110.0, 140.0],
      "quality": 0.98,
      "clear": true,
      "sharpness": 31.4,
      "matched": true,
      "identity_id": "...",
      "display_name": "Alice",
      "similarity": 0.95
    },
    {
      "bbox": [200.0, 30.0, 280.0, 130.0],
      "quality": 0.81,
      "clear": true,
      "sharpness": 27.9,
      "matched": false
    }
  ]
}
```

`match_status` is one of: `pending`, `matched`, `unknown`, `no_face`, `failed` (the frame could not be processed and was set aside).

Top-level `matched` / `identity_id` / `similarity` describe the **largest recognised** face, even when a stranger stands in front. `faces` lists every detected face, largest first, and every one of them counts for events.

- `clear` is false for a face too small, blurred or uncertain to recognise anybody by. `sharpness` is present with InsightFace only.
- `unknown_count` is the number of clear faces that match nobody; `unclear_count` the number of unrecognised faces that are not clear.
- `things` lists the animals, vehicles and other things found, surest first: `kind`, `category`, `confidence` (0–1), `bbox`, and the names the dashboard shows, `name` and `category_name`. People whose face was found are not in it, nor kinds set to **Ignore** on the dashboard; it is empty with `OBJECT_DETECTION=off`. See [Things and animals](../how-to/things-and-animals.md).

### `GET /ingest/visit/{visit_id}`

Poll the **finalized visit** event for a wake burst (`visit_id` from form fields). Same JWT gate as other ingest routes when `AUTH_MODE=required`.

| Query | Required | Description |
| ----- | -------- | ----------- |
| `device_id` | no | Device that sent the visit. Without it, a `visit_id` used by several devices returns `409`. Defaults to the JWT `device_id` claim. |
| `request_id` | no | `request_id` of any frame in the visit. Use it when a device reuses visit ids, to avoid reading an earlier visit. |

A visit is finalized by `visit_end`, by `VISIT_MAX_FRAMES` (further frames continue in a new visit with the same id), or after `VISIT_IDLE_TIMEOUT_SECONDS` without frames. A device that sends the same `visit_id` again later (by frame timestamp) starts a new visit.

**Response when pending:**

```json
{ "visit_id": "550e8400-...", "status": "pending" }
```

**Response when finalized:** includes `summary`, `identities`, `possible_identities`, `tracks`, `frame_count`, `unknown_track_count`, `unclear_face_sightings`, `recognition_status`, and primary `matched_identity_id` (the person recognised in the most frames).

`things` lists each kind of thing seen in the visit, animals first: `kind`, `category`, `most_at_once` (the most in one frame), `frames`, `best_confidence`, `best_frame`, `best_bbox`, `first_ts_ms` and `last_ts_ms`, with `name` and `category_name`. `thing_times` gives each kind's times on screen, as `appearances` does for a person, each stretch with its surest sighting (`best`).

`appearances` says when each track (person) was seen, one entry per track:

| Field | Meaning |
| ----- | ------- |
| `track_id`, `identity_id`, `display_name`, `confirmed` | As in `tracks` |
| `first_ms`, `last_ms` | First and last sighting, in milliseconds from the first frame of the visit: for a clip, the time into the clip |
| `segments` | Stretches on screen: `start_ms`, `end_ms`, `first_frame`, `last_frame`, `frames`. A gap of more than 2 frames starts a new one |
| `sightings` | Every frame the track was seen in: `offset_ms`, `timestamp_ms` (the frame's own time), `frame` (0 is the visit's first), `similarity` (when the face matched the person, else `null`), `bbox`, `clear` |

Visits saved before this was added have an empty list. The frame itself is `GET /dashboard/api/events/{event_id}/frames/{frame}/photo` (any dashboard role; `?size=small` for a smaller copy, `?track=t1` for that person's face only, `?thing=dog` for that kind's box only), while the photo is kept (`FRAME_RETENTION_DAYS`).

`POST /dashboard/api/events/{event_id}/compare` (operator) compares reference photos with the people of a visit: multipart `photos` (JPEG or PNG, at most 20) with one `labels` entry each; photos with the same label are one person. For each label it answers `photos` (`file`, `used`, `problem`) and `matches`: the tracks at least `lowest_shown` alike, most alike first, each with `similarity` and `likely` (at least `match_min_similarity`). Join them to `appearances` by `track_id` for the times. The photos are not stored. A visit that is not one gives 404; a visit with people but no faces kept to compare with (recorded before this was added, or with another face model) gives 409 rather than an empty answer.

`identities` lists people with enough evidence (`VISIT_MIN_MATCHES`). Somebody recognised in too few frames is in `possible_identities` instead, and the summary says so: `1 unknown (possibly Alice) at front`.

### `POST /ingest/video`

Upload a short video clip; the server samples JPEGs across the **whole** clip (see `VIDEO_SAMPLE_FPS` / `VIDEO_MAX_FRAMES`) and ingests them as **one visit** (`visit_end` on the last frame). Requires OpenCV (`pip install -e ".[ml]"`).

| Part | Location | Required | Description |
| ---- | -------- | -------- | ----------- |
| `device_id` | form | yes | Device id |
| `camera_name` | form | yes | Camera label |
| `timestamp_ms` | form | yes | Epoch ms for the first sampled frame |
| `location` | form | no | Optional |
| `visit_id` | form | no | Wake id; server generates one if omitted |
| `wait_seconds` | form | no | `0`–`120`; wait for visit finalize |
| `video` | file | yes | Short clip (mp4/mov/avi/…) |

**Response `202`:** `{ "visit_id", "frame_count", "duration_seconds", "sampled_every_seconds", "request_ids", "s3_keys", "status": "accepted" }`. `warning` is added when only part of the video could be read. With wait, may include finalized visit fields.

Each frame gets `timestamp_ms` plus its position in the clip.

### `POST /ingest/frame`

Accept one JPEG frame, store in MinIO, publish job to Kafka. Matching still runs in `fr_worker`.

**Status:** `202 Accepted` by default. With `wait_seconds` > 0, may return `200` once match audit is ready.

#### Request

| Part | Location | Required | Description |
| ---- | -------- | -------- | ----------- |
| `device_id` | form field | yes | Logical device id (trimmed; non-empty) |
| `camera_name` | form field | yes | Camera label on device |
| `timestamp_ms` | form field | yes | Epoch milliseconds (≥ 0) |
| `location` | form field | no | Optional location string |
| `wait_seconds` | form field | no | `0`–`60`. If > 0, wait for worker match before responding |
| `visit_id` | form field | no | Wake-burst id shared by frames in one doorbell wake |
| `visit_end` | form field | no | `true`/`false` (default false). Finalize visit when true (requires `visit_id`) |
| `frame` | file upload | yes | JPEG file (`image/jpeg`) |
| `Authorization` | header | if `AUTH_MODE=required` | `Bearer <JWT>` (RS256) |
| `Idempotency-Key` | header | no | Safe retry key (scoped per `device_id`) |
| `X-Request-ID` | header | no | Correlation id; server generates UUID hex if omitted |

**Content-Type:** `multipart/form-data`

#### Success response `202` (default, no wait)

Headers:

```http
X-Request-ID: a1b2c3d4e5f64789...
Content-Type: application/json
```

Body:

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "s3_key": "raw/dev1/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg"
}
```

#### Success response with wait (`wait_seconds=15`)

May be `200` when match finished, or `202` with `match_status: "timeout"`:

```json
{
  "request_id": "a1b2c3d4e5f64789a0b1c2d3e4f56789",
  "s3_key": "raw/dev1/front/2024/03/09/a1b2c3d4e5f64789a0b1c2d3e4f56789.jpg",
  "match_status": "matched",
  "matched": true,
  "identity_id": "...",
  "display_name": "Alice",
  "similarity": 0.95,
  "no_face": false,
  "model_name": "deterministic-v1",
  "min_similarity": 0.4,
  "face_count": 1,
  "faces": [
    {
      "bbox": [0.0, 0.0, 1.0, 1.0],
      "quality": 1.0,
      "matched": true,
      "identity_id": "...",
      "display_name": "Alice",
      "similarity": 0.95
    }
  ]
}
```

- `request_id` — server-assigned frame ID used by the audit log, Kafka message, and worker. The `X-Request-ID` header correlates the HTTP attempt.
- `s3_key` — object key in `S3_BUCKET_RAW` (see [S3 key layout](s3-key-layout.md)).
- `matched` / `match_status` — whether anybody in this frame was recognised (not the multi-frame voting event).
- `faces` / `face_count` — every face in that JPEG; see [`GET /ingest/result`](#get-ingestresultrequest_id).

#### Error responses

| Status | When | Example `detail` |
| ------ | ---- | ---------------- |
| `415` | Invalid JPEG (SOI/EOI, size) | `"missing JPEG EOI marker (expected FF D9)"` |
| `422` | Validation (empty device, bad timestamp) | `"device_id and camera_name are required"` |
| `401` | JWT missing/invalid (`AUTH_MODE=required`) | `"missing bearer token"` |
| `502` | S3 or Kafka failure after validation | `"s3 upload failed: ..."` |
| `409` | Same retry key in progress or reused with different pending upload data | `"Frame upload already in progress"` |
| `503` | Redis unavailable for an upload with an idempotency key | `"Idempotency store unavailable"` |

#### Example: PowerShell

```powershell
curl.exe -X POST "http://localhost:8000/ingest/frame" `
  -H "X-Request-ID: my-trace-001" `
  -H "Idempotency-Key: upload-2024-03-09-001" `
  -F "device_id=doorbell-01" `
  -F "camera_name=front" `
  -F "timestamp_ms=1710000000000" `
  -F "location=porch" `
  -F "wait_seconds=15" `
  -F "frame=@C:\photos\visitor.jpg;type=image/jpeg"
```

Poll later if you did not wait:

```powershell
curl.exe "http://localhost:8000/ingest/result/YOUR_REQUEST_ID"
```

#### Example: Python `httpx`

```python
import httpx

with open("visitor.jpg", "rb") as f:
    r = httpx.post(
        "http://localhost:8000/ingest/frame",
        data={
            "device_id": "doorbell-01",
            "camera_name": "front",
            "timestamp_ms": 1710000000000,
            "location": "porch",
        },
        files={"frame": ("visitor.jpg", f, "image/jpeg")},
        headers={"Idempotency-Key": "upload-2024-03-09-001"},
    )
assert r.status_code == 202
body = r.json()
print(body["request_id"], body["s3_key"])
```

#### Idempotent replay

If `Idempotency-Key` was used on a prior successful upload for the same `device_id`, the service returns **the same** `202` body from Redis without re-uploading (TTL: `INGEST_IDEMPOTENCY_TTL_SECONDS`).

Redis key: `ingest:idemp:{device_id}:{idempotency_key}`.

## Sequence (ingestion only)

```mermaid
sequenceDiagram
  participant Edge as Edge_device
  participant API as fr_ingest
  participant Redis as Redis
  participant S3 as MinIO
  participant Kafka as Redpanda

  Edge->>API: POST /ingest/frame (multipart)
  API->>API: Validate JPEG, assign request_id
  opt Idempotency-Key
    API->>Redis: GET idempotency cache
    Redis-->>API: hit → 202 replay
  end
  API->>S3: put_object (raw bucket)
  API->>Kafka: produce FrameIncomingMessage
  API-->>Edge: 202 { request_id, s3_key }
```
