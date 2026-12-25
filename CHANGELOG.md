# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Recognition:** things and animals, beside faces. The worker also finds dogs, cats, cows and other animals, cars, motorbikes, bicycles, buses and trucks, backpacks, handbags, suitcases and umbrellas, and people whose face it cannot see, with YOLOX-s (Megvii, Apache 2.0; about 40 ms a photo). A visit keeps every kind it saw, how many at once, when, and its surest sighting, and says so: *A dog and 2 cars at Porch*. A camera that sends photos without a visit reports a kind once it is in two photos within `VOTE_WINDOW_SECONDS`, and not again until it was gone for `OBJECT_QUIET_SECONDS`. A visit with no face in it, only things or nothing the models know, is no longer an unknown visitor: it gets the new status `no_face`, is still kept and sent, and is not deleted with unknown visitors. `python -m fr_ops model` also downloads and checks the model; without it the worker goes on with faces only. New settings `OBJECT_DETECTION`, `OBJECT_MODEL_PATH`, `OBJECT_DETECTION_SIZE`, `OBJECT_MIN_CONFIDENCE`, `OBJECT_MIN_FRAMES` and `OBJECT_QUIET_SECONDS`. Migration 0015 adds the status, the event type `object_detection` and `event_things`, kept by the database from the events ([Things and animals](docs/how-to/things-and-animals.md))
- **Dashboard:** things and animals on screen. All 80 kinds the model knows are kept, in 12 categories. Live view, *Check a photo* and a visit's photo draw a light blue, dashed box on each, with its name and how sure the model is (*dog 87%*); *Check a video* and a visit with several photos show each kind's times on screen with a picture at each time, as for people. Activity tags each visit with its kinds (*Dog ×2*), says *Nothing recognised* for a visit with nothing in it, and filters by any thing, a category or one kind (new `thing` on `/dashboard/api/events`, and `/dashboard/api/things` for the kinds seen). *Record to Activity* also sends live pictures with only animals or things. The spreadsheet gets a last column, *animals and things*
- **Dashboard:** rules for animals and things. *Settings → Animals and things* gives each category, and any kind on its own, a pop-up, a sound, sending, or **Ignore**. Animals and people whose face is not seen pop up to begin with, vehicles and bags are kept without a pop-up, and other things are ignored. An ignored kind is not saved with photos or visits, not reported from cameras without visits, and not drawn on the live view or photo checks. A visit is alerted when one of its people or its things asks for it; a pop-up raised by a thing is headed with its category. `GET`/`PUT /dashboard/api/settings` carry `thing_alerts` and `thing_catalogue`; alerts carry `alert_by` and `thing_alerts`, and sent notifications `things` ([Things and animals](docs/how-to/things-and-animals.md#rules-watch-keep-or-ignore))
- **Dashboard:** groups of your own. Administrators add, rename, order and delete groups on *Settings*, each with its own pop-up, sound and send rules; Blocked, VIP and Staff are there to begin with, and Blocked stays first. A person can be in several groups, and gets the alerts of the first of them. A **hidden** group is for people to ignore: no alerts, and left out of Activity, the overview and the live view, while their visits are still recorded (*Show hidden groups* in Activity). New `GET`/`POST`/`PATCH`/`DELETE /dashboard/api/groups` and `PUT /dashboard/api/people/{identity_id}/groups`; event rows and people carry `groups`. Migration 0014 moves each person's group and the changed alert rules of Blocked, VIP and Staff into the new `person_groups` and `identity_groups` tables
- **Dashboard:** Activity finds people faster. One *Person* box to type a name in or pick from the registered people (with photo, groups, visits and when last seen). A chosen person gets a card with their visits in all, first and last seen and the cameras that saw them most, above their visits shown like a call log. A *Source* filter (cameras, photo checks, video checks, live view) and one-click days (*Today*, *Yesterday*, *Last 7 days*, *Last 30 days*). *Find by photo* searches by a face among the visits the filters show; Search by photo opens it. New `GET /dashboard/api/people/{identity_id}`; `GET /dashboard/api/events` takes `source` and its rows carry it; `POST /dashboard/api/search` takes `filtered=true` and the events filters

### Changed

- **Dashboard:** a new look, in light and dark: midnight and gold, or warm ivory. The top bar switches between *Match computer*, *Light* and *Dark*, kept on that computer. The pages are listed on the left in five groups (Watch, Review, Find and check, People, Admin), and open from a menu button on phones. Each page has a title, a line on what it is for and its buttons at the top; longer help is folded away. Colours mean the same everywhere. Groups have a page of their own. People are listed first, with a group filter and four orders, the forms to add people open from the top, and Consent, Add a photo and Remove are under *⋯*. Activity is shown by day, with the filters in use as chips that remove them. Settings has a menu of its parts and a Save bar that stays on screen. `GET /dashboard/api/people` takes `group` and `sort`

### Fixed

- **Dashboard:** on a phone, *Settings* was wider than the screen and cut off on the right, and tables on *Groups* and *Accounts* made the browser zoom the page out: a table now scrolls in its card, and the rules' ticks fit beside their names. Activity's *Last 30 days* was hidden off the side; the days are now two rows
- **Dashboard:** *Look for these people* in *Check a video* used a photo of somebody else among a person's photos without a word, so that it could find that other person. Such a photo is now named: *looks like none of the other photos of this person*
- **Dashboard:** adding an unknown visitor from a visit did not change that visit: it still said "unknown", stayed in *Unknown visitors* and was not in the person's history. Now the visit is named too (*named by you*), and the other visits with an unknown visitor whose face matches are offered, ticked when the match is enough to name somebody, to name in one go. New `POST /dashboard/api/people/{identity_id}/visits`; `POST /dashboard/api/events/{event_id}/register` answers `visit` and `others`
- **Dashboard:** search by photo said "% alike" where everywhere else says "% match", for the same number. It says *match* now, and explains it once
- **Dashboard:** search by photo never found a photo tried on *Check a photo*, and such photos were not in Activity: a single photo was never confirmed by a second. Each is now a visit of one photo, kept in Activity as a *photo check*. *Save to Activity* (ticked to begin with) can be unticked to only try a photo out: nothing is stored and nobody is notified (`save=false`)
- **Dashboard:** *Check a video* refused clips over 6 MB ("request body exceeds 6291456 bytes"): its uploads were held to the photo limit. They now get `VIDEO_MAX_UPLOAD_BYTES` (50 MB by default), like the cameras' videos
- **Dashboard:** with a million visits, the alerts check (every 4 s on every open screen) takes 2 ms instead of 190 ms, one person's visits 6 ms instead of 2.2 s, and the 30-day overview 1.7 s instead of 32 s or more. Open home pages share one overview for 10 seconds. Ten people using the dashboard at once no longer make the cameras' results late (51 s before, 0.4 s now): the overview reads a short summary of each visit instead of all its data ([load test report](loadtest/REPORT.md#a-million-visits-december-2026))
- **Recognition:** with 20,000 registered people the vector index sometimes missed the right person (47 of 50 in one load test, 98 of 100 in another). It now searches more widely and named the right one 100 times in 100, in 7 ms
- **Dashboard:** search by photo found 92% of a registered person's visits and 59% of an unknown visitor's in a million. It now compares fingerprints of all faces, then the closest exactly, and found all of them; the faces of the people the photo looks like are compared exactly as well
- **Privacy:** erasing a person no longer stops recognition on all cameras while the history is searched. The search runs first, and only what was saved meanwhile is looked at under the lock
- **Database:** the audit log is no longer kept for ever: rows older than `AUDIT_RETENTION_DAYS` are deleted, a little at a time, so that results are not held up
- **Worker:** deleting old unknown visitors and audit rows no longer holds up recognition. It runs in its own thread, a little at a time, rests as long as each batch took, and waits while photos are more than 1 s late. Old unknown faces are found by two new indexes (migration 0011) and deleted 2,000 at a time; before, one statement deleted all of them, 100,000 faces in 9.4 s. With a million visits the cameras were up to 12 s late while deleting, now 3.5 s ([load test report](loadtest/REPORT.md#fixed-afterwards-live-view-deleting-people-page-cold-start))
- **Dashboard:** five browsers on the live view no longer make the cameras late (14.5 s before, 2.8 s now). All browsers share `LIVE_VIEW_PICTURES_PER_SECOND` pictures a second, and the live view pauses while the cameras' photos are more than `LIVE_VIEW_CAMERA_DELAY_SECONDS` late
- **Dashboard:** the People page shows 100 people at a time with *Show more* and searches by name on the server: 30 KB instead of 6 MB with 20,000 people. The person lists of Activity and of adding a face from the live view find people by name too
- **Dashboard:** *History* of a person sometimes showed an empty Activity list, because two loads of it overlapped
- **Database:** after a restart the cameras were up to 13 s late for two minutes, now at most 4 s: the database reads in again what it had in memory (`pg_prewarm`, migration 0012), and a starting worker reads in the registered faces and the indexes each new visit is added to (`WORKER_WARM_UP`)
- **Dashboard:** importing a ZIP of photos no longer makes cameras late (13 s before, 1.5 s now): the API uses 2 cores for faces (`API_EMBEDDING_THREADS`)
- **Infra:** building a large index no longer fails with `could not resize shared memory segment`: the database container has 2 GB of shared memory (`POSTGRES_SHM_SIZE`)
- **Registration:** `POST /identities/register` and `/tools/register` no longer return 500 after saving the person
- **Worker:** one unprocessable frame no longer stops the worker for good; it is copied to `frames.failed` and skipped. Outages are retried (`WORKER_RETRY_SECONDS`)
- **Ingest:** over-long `device_id`, `camera_name`, `location` and `visit_id` are rejected with 422, and JPEGs above 100 megapixels with 415
- **Worker:** stopping or restarting it no longer holds up recognition for about 45 seconds: on SIGTERM it finishes the frame and hands its cameras over. After a crash, another worker takes over after about 10 seconds
- **Worker:** it no longer stops after the computer slept or the queue was briefly unreachable, but reconnects and goes on
- **Visits:** a visit without `visit_end` is finalized after `VISIT_IDLE_TIMEOUT_SECONDS` instead of vanishing; a failed database commit no longer loses the event; visits are scoped per device, and a reused `visit_id` gets its own event (`request_id` is now `visit:{first frame request_id}`)

- **Voting:** every face in a frame counts, not only the largest, and each person gets their own event; a second stranger is reported while the first is on cooldown. A name that matched too rarely is passed on as `possible_identities` of an unknown event
- **Visits:** one matching frame no longer names a whole visit (`VISIT_MIN_MATCHES`); weak matches are listed in `possible_identities`. A visit that reaches `VISIT_MAX_FRAMES` continues in a new visit
- **Video:** the whole clip is sampled instead of the first 15 seconds, with correct frame times; damaged files give a `warning`
- **Infra:** Redpanda advertises `127.0.0.1` instead of `localhost`, which can mean IPv6 and delayed first messages by up to 20 seconds. Set `KAFKA_BROKERS=127.0.0.1:19092` in `.env` and recreate the container
- **Registration:** registering an existing name with another face is refused (`409`) instead of replacing that person's face
- **Security:** requests sent by other websites are refused, and pages without sign-in only work under local names, IP addresses and `TRUSTED_HOSTS`
- **Security:** a JWT with a `device_id` claim only sees results of that device
- **Ingest:** a slow upload, object store or queue no longer holds up other requests; oversized bodies are refused while they arrive (`413`); a frame reported as failed is not delivered later
- **Health:** `/healthz` checks database, Redis, queue and storage, and returns `503` when one is down
- **Health:** `/healthz` also looks at the worker and says `degraded` when nobody recognises the photos
- **Worker:** one that hangs for 5 minutes ends itself, so that it can be restarted
- **Logs:** all structured fields are written, so notification logs say who and where
- **Metrics:** paths are recorded as routes instead of once per id; at most 100 device labels; crashes are counted
- **Auth:** a non-English character in the admin token no longer causes a 500
- **Config:** settings that can never work are refused at startup
- **Security:** a refused start no longer prints passwords or the admin token
- **Tests:** failure drills check that the worker recovers; a test without a `unit` or `integration` marker is an error

### Changed

- **Database:** migration `20261223_0008` adds a vector index (HNSW) for naming registered people, and indexes for the alerts check, cameras and the audit log; `20261223_0009` adds `event_people`, who was at each visit; `20261223_0010` adds fingerprints of the faces seen at visits for search by photo (`event_face_bits`), and a short summary of each visit for the overview (`event_summary`). The database keeps all three up to date itself. With a large history an update takes a while (0010: 29 s for a million visits): run `docker compose run --rm migrate` before `docker compose up -d` ([database memory](docs/configuration.md#database-memory))
- **Infra:** the production database starts with more memory (`POSTGRES_SHARED_BUFFERS`, `POSTGRES_EFFECTIVE_CACHE_SIZE`, `POSTGRES_MAINTENANCE_WORK_MEM`)
- **Privacy:** camera photos are deleted after `FRAME_RETENTION_DAYS` (default **30**; `0` keeps them). `DELETE /identities/{id}` now deletes the person's face data, and `?erase=true` also their photos and their name in the history
- **MLflow:** enrollment runs no longer contain the person's name and photo
- **Database:** migration `20261218_0004` allows several reference photos per person. Run `alembic upgrade head` before starting the new version. Migration `20261218_0005` **permanently deletes** the face data of people who were deactivated earlier
- **API:** `/identities/register` and `/identities/{id}/enroll` add photos, and return `409` with a `code` on conflicts; new form fields `separate_person`, `replace`, `allow_mismatch`; unsuitable reference photos get `422`
- **API:** top-level `matched` / `identity_id` of a frame result describe the largest *recognised* face
- **Events:** one frame can lead to several events; `request_id` of an event from a frame with several faces ends in `:{identity_id}` or `:unknown`
- **Defaults:** `EMBED_MAX_FACES_PER_FRAME` 5 → 20, `VISIT_MAX_FRAMES` 60 → 300, `VIDEO_MAX_FRAMES` 30 → 240, `VISIT_TRACK_EMB_THRESHOLD` 0.55 → 0.40

### Security

- **Queue:** sign-in and encryption (`KAFKA_USERNAME`, `KAFKA_PASSWORD`, `KAFKA_TLS`). `APP_ENV=prod` now refuses to start without a queue password
- **API:** HTTPS without a proxy (`INGEST_TLS_CERT_FILE`, `INGEST_TLS_KEY_FILE`)
- **Infra:** Compose publishes all ports on `127.0.0.1` only
- **Config:** `APP_ENV=prod` refuses to start with sign-in off, published or missing passwords, a short admin token, the open registration page or the stand-in face model. Otherwise the API warns when other devices can reach it with such settings
- **Ingest:** request limits per address, per device and for wrong admin tokens, answered with `429` and `Retry-After` (`RATE_LIMIT_*`)
- **CI:** known security problems in packages and code are looked for on every push and every week; actions are pinned by commit
- **Dashboard:** its files are served only from the folder's own listing, and a ZIP import shows only its own messages about a photo; other errors go to the log (found by GitHub's code scanning)

### Added

- **Dashboard:** *Check a video* shows when each person is on screen: a bar over the length of the clip, the times of each stretch (`0:03.5–0:09.0`), and their face at each. Clicking one shows that frame with boxes on everybody in it, and moves the video there. Unknown people are listed one by one
- **API:** a finalized visit (`GET /ingest/visit/{visit_id}`, `GET /dashboard/api/video/{visit_id}`) has `appearances`: every sighting of each person with its time from the first frame, frame number, match and box, and the stretches they make. `GET /dashboard/api/events/{event_id}/frames/{frame}/photo` gives one frame of a visit, or with `?track=` the face of one person in it. Visits saved before have no times
- **Dashboard:** *Check a video* can look for particular people: add a name and photos for each, and the result says who in the video matches them and when they are on screen. The photos are not stored and nobody is added to People. `POST /dashboard/api/events/{event_id}/compare` takes `photos` with a `labels` entry each (at most 20) and gives the matching tracks of each label
- **Dashboard:** a visit opened from Activity shows when each person was seen in it: a bar over the visit, the times from its first photo, and their face at each; clicking one shows that photo. `GET /dashboard/api/events/{event_id}` gives this as `seen`
- **Dashboard:** *Search by photo* says, under each visit found, when the face was on screen in it: the times from the visit's first photo, how many photos, and the face at each time; clicking one shows that photo. `POST /dashboard/api/search` gives this as `seen` for each visit. Migration `20261224_0013` adds `event_faces.track_id`, which person of a visit each kept face belongs to; it adds a column without rewriting the table
- **Settings:** `AUDIT_RETENTION_DAYS` (default 30, at least as long as photos are kept) and `EMBEDDING_THREADS`
- **Settings:** `LIVE_VIEW_PICTURES_PER_SECOND` (default 3), `LIVE_VIEW_CAMERA_DELAY_SECONDS` (default 2) and `WORKER_WARM_UP` (default true)
- **API:** `GET /dashboard/api/people` takes `search`, `limit` and `offset` and returns the number found in `X-Total-Count`; without `limit` it still returns everybody. `POST /dashboard/api/live` takes `viewer` and returns `next_in_ms`
- **Database:** migration 0011 (two small indexes to find old unknown visits and faces) and 0012 (the `pg_prewarm` extension; the Compose files load it with `shared_preload_libraries`). Without the extension the warm-up is skipped and a warning logged
- **Load test:** `cold-start`, a restart with an empty database cache, without and with warming up; the live view test runs 1 and then 5 browsers
- **Load test:** tests for a million visits: dashboard screens, analysts, sign-in, live view, ZIP import, deleting old unknown visitors, erasing a person, Redis and storage outages, and an hour's run
- **Dashboard:** `/dashboard` with a live camera view (green box and name for registered people, red for strangers, click a face to register it), and to try photos and videos with boxes around the faces and the time taken, register and remove people, and read the history ([use the dashboard](docs/how-to/use-the-dashboard.md)). Needs `ADMIN_API_TOKEN`; `DASHBOARD_ENABLED=false` switches it off
- **Dashboard:** an overview of today (visits, known people seen, unknown visitors, visits by hour, latest activity); Activity with photos, filters by person, camera, known or unknown and dates, and download as a spreadsheet; a list of unknown visitors to review, where a face can be added from the photo; *Not this person* to correct a wrong identification; people with their visits, first seen and last seen. A dark theme and plain wording throughout
- **Dashboard:** *Record to Activity* in the live view sends a picture a second with a face in it as camera "Live view", so that the computer's camera works like a real one
- **Dashboard accounts:** user names and passwords (scrypt) with three roles: viewer, operator and administrator, enforced on every request, including `/identities`. First passwords must be changed; sessions end after 30 idle minutes or 12 hours. The first administrator is added with `python -m fr_ingest.accounts add-admin`. `ADMIN_API_TOKEN` still works, as an administrator
- **Access record:** who signed in, changed something, looked at photos or the list of visits, searched or downloaded, and what was refused (`GET /dashboard/api/access-log`)
- **Consent:** a record per person (how, for what, who recorded it); withdrawing removes the person. ZIP import records it for everybody in the file
- **Unknown visitors** are deleted after `UNKNOWN_RETENTION_DAYS` (off by default), with their photos and face data
- **Search by photo:** each event now keeps the face data it saw (table `event_faces`), deleted with the event or the person
- **Add people from a ZIP:** a folder per person, or photos named after them
- New tables `users`, `user_sessions`, `access_log`, `person_consents`, `event_faces` (migration `20261222_0007`)
- **Dashboard:** groups (blocked, VIP, staff) and alert rules per group: a pop-up and a sound on every open dashboard, and whether the alert is sent; alerts not sent are recorded as `suppressed`. A list of today's alerts. The camera's face next to the registered photo, which is now kept from the first registration photo. A Settings page for alert rules, `MATCH_MIN_SIMILARITY` and `FRAME_RETENTION_DAYS`, applied everywhere without a restart (new table `app_settings`, migration `20261222_0006`)
- **API:** frame results include `min_similarity`, the score a match needs
- **Docs:** [what competitors offer](docs/research/competitors.md), with India in focus
- **Production:** an installation for real use with its own passwords, HTTPS, a sign-in for every part, restart after crashes, tokens for cameras, and alerts by Telegram, email or ntfy ([run in production](docs/how-to/run-in-production.md))
- **Backups:** encrypted, every day, each one proven by restoring it. Restoring does not bring back people who were removed later (`python -m fr_ops`)
- **Tests:** `pytest -m production` starts that installation and breaks it on purpose
- **CI:** all tests run on GitHub, including video and the real face model; a skipped test counts as failed
- **Install:** `constraints.txt` fixes the versions of all packages
- **Face quality:** faces too small, blurred or uncertain to recognise are marked `clear: false` and no longer counted as separate strangers
- **Reference photos:** up to `IDENTITY_MAX_PHOTOS` per person
- **Registration API:** `POST /identities/register`, list/enroll/deactivate under `/identities` with `ADMIN_API_TOKEN`
- **Ingest match result:** optional `wait_seconds` on `POST /ingest/frame` and `GET /ingest/result/{request_id}`
- **Embeddings:** Optional InsightFace backend (`EMBEDDING_BACKEND=insightface`, `pip install -e ".[ml]"`); pgvector dim widened to 512; deterministic stub remains CI default
- **Load test:** Locust cameras against a throw-away copy of the app, with checks for lost, repeated and misnamed photos ([loadtest](loadtest/README.md), [results](loadtest/REPORT.md))
- **Docs:** all problems of the December 2026 review with cause, fix and test ([problems and solutions](docs/problems-and-solutions.md#review-of-december-2026--missed-visitors-face-data-and-reliability))
- **Docs:** Registration expose guide (LAN + Cloudflare Tunnel), HTTP API identities section, getting-started/config/stages aligned; [register identities](docs/how-to/register-identities.md)
- **Multi-face stills (Phase 1):** `embed_all()` on embedders; worker matches up to `EMBED_MAX_FACES_PER_FRAME` faces per JPEG; ingest result includes `faces` / `face_count` (primary fields unchanged for voting)
- **Visit sessions (Phase 2):** optional `visit_id` / `visit_end` on `POST /ingest/frame`; Redis visit aggregate; one `visit:{id}` event + notify; `GET /ingest/visit/{visit_id}`
- **Video multi-identity (Phase 3–4 start):** `POST /ingest/video` samples a clip into a visit burst; within-visit face tracks (IoU + embedding); visit events include `tracks`
- **Docs:** Multi-identity how-to + design status ([how-to](docs/how-to/multi-identity-video.md), [design](docs/future/multi-identity-video.md)); indexes/architecture/troubleshooting aligned

- **Docs:** [Feedback and retraining (planned)](docs/future/feedback-and-retraining.md) — current gaps, schema reference, proposed Stages 9–12
- **Observability:** MLflow (MinIO artifacts + Postgres backend), Prometheus, Grafana in Compose; `fr_ingest`/`fr_worker` metrics; optional MLflow on enroll — [how-to](docs/how-to/observability.md)
- **Infra:** Switch object storage images to community forks `pgsty/minio` and `pgsty/mc` (upstream Hub images no longer published)
- **CI:** Run Docker integration job on `ubuntu-latest` (Compose images are Linux-only; Windows runners cannot pull them)
- **Stage 1:** `infra/docker-compose.yml` (Postgres 16 + pgvector, Redis 7, MinIO, Redpanda), init SQL, bucket/topic bootstrap, `infra/verify-stage1.ps1`, [run local stack](docs/how-to/run-local-stack.md)
- **Stage 2:** Alembic stack, `src/fr_core/db/` ORM models, initial schema migration, [add database migration](docs/how-to/add-database-migration.md)
- **Stage 3:** `fr_ingest` FastAPI service — `POST /ingest/frame`, JPEG validation, S3 put, Kafka produce, JWT auth, Redis idempotency, [run ingestion API](docs/how-to/run-ingestion-api.md)
- **Stage 4:** `fr_worker` — Kafka consumer, MinIO fetch, `audit_log` with idempotent stages, [run worker](docs/how-to/run-worker.md)
- **Stage 5:** `identity_embeddings` migration, deterministic embedder, enroll CLI (`python -m fr_core.enroll`), pgvector search, [enroll and match](docs/how-to/enroll-and-match.md)
- **Stage 6:** Redis temporal voting, cooldown, `events` persistence, [temporal voting](docs/how-to/temporal-voting.md)
- **Stage 7:** Log notification dispatcher, one `notifications` row per event, [notifications](docs/how-to/notifications.md)
- **Docs:** [Stage reference](docs/stages/README.md) (in-depth Stages 0–7), [technical reference](docs/reference/README.md) (API, Kafka, Redis, audit, sequences), CI workflow, integration/unit tests per stage
- **Tests:** `pytest` markers `unit` and `integration`; stage integration tests through Stage 7

### Changed

- `README.md`, `docs/getting-started.md`, `docs/design-overview.md`, `docs/architecture.md`, `docs/configuration.md`, `docs/implementation-roadmap.md`, `docs/README.md`, `docs/how-to/README.md`, stage 3/5 pages, HTTP reference, troubleshooting — aligned with Stages 0–8 plus registration API / match-result
- `pyproject.toml` — runtime deps for FastAPI, boto3, Kafka, Redis, pgvector, JWT
- `.env.example` — variables for ingestion hardening, embeddings, voting, notifications

### Fixed

- Worker match/search now uses `embedder.model_name` (aligned with HTTP enroll); stage5 match is idempotent on retry
- Notify even when event row already existed; heal missing notify on voting skip-path; event insert unique-race uses SAVEPOINT
- Reuse Redis voter + notification dispatcher across worker messages; register form enforces `display_name` max length
- Gate `/tools/register` via `TOOLS_REGISTER_ENABLED`; JWT on `/ingest/result`; bind JWT `device_id` claim to form
- Early idempotency Redis put; async `wait_seconds`; embed outside DB sessions; reuse identity by display name on register
- Stage4 integration test uses `DATABASE_URL` (host port 5433) instead of hardcoded 5432
- Documented review bugs/fixes in [problems-and-solutions](docs/problems-and-solutions.md#hardening-pass-post-stage-8--bugs-found-in-review-and-fixes)
- SQLAlchemy Postgres enums bind **values** (`active`, `succeeded`) not member names (`ACTIVE`, `SUCCEEDED`) via `_pg_enum()` in `models.py`

### Removed

- `CONTRIBUTING.md` and `docs/contributing.md` (personal org project)
- `infra/.gitkeep` (replaced by Compose layout)

## [0.1.0] - 2026-04-16

### Added

- `fr_core` package: `AppSettings`, `FrameIncomingMessage`, `python -m fr_core.config_check`
- `pyproject.toml`, `.env.example`, `.gitignore`
- Documentation under `docs/` (design overview, getting started, configuration, architecture, roadmap)
- Reference materials under `docs/references/` (PDF/DOCX)
