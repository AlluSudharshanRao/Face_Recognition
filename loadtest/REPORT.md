# Load test results, 18 December 2026

Apple M4 with 10 cores and 16 GB, commit `9ddb5a3`, 1280x720 photos, one worker unless noted. Locust 2.48.0 ran on the same computer, next to other programs. A camera sends 2 photos a second. Every test ran once; tests that had a mistake in them were corrected and repeated.

**No accepted photo was lost, handled twice or misnamed** (about 7,700 photos). One worker handles **6 to 7 photos a second, which is 3 cameras**.

The same with a long history (a million visits and 20,000 people): [A million visits, December 2026](#a-million-visits-december-2026).

## Cameras

| Cameras | Photos a second | Result after (half / 95%) | Keeps up |
|---|---|---|---|
| 1 | 2 | 0.15 s / 0.7 s | yes |
| 2 | 4 | 0.14 s / 0.6 s | yes |
| 3 | 6 | 0.20 s / 0.6 s | yes |
| 4 | 8 | 2.8 s / 8 s | no, the queue grows |
| 5 | 10 | 10 s / 20 s | no |
| 10 (20 s long) | 20 | 17 s / 36 s | no |
| 20 (15 s long) | 40 | 34 s / 70 s | no |

Beyond the limit nothing fails: photos wait in the queue, and get their result late. Delays there grow with the length of the test. With two workers, 20 cameras were handled at 8.2 instead of 6.7 photos a second (+22%), because one worker already uses 4 to 5 cores.

## Everything else

| Test | Result |
|---|---|
| 500 photos at once | all accepted within 2.8 s, all done after 83 s |
| 6 faces in a photo | 0.5 s / 1.4 s, all names right |
| 20 faces in a photo | 1.8 s / 2.8 s, all names right; more than about one such photo a second is too much |
| 50 visits and 5 clips at once | 55 of 55 have one event with the right names |
| 100, 1,000, 10,000 registered people | no difference: 0.13 to 0.17 s / 0.6 to 0.8 s |
| 61 people registered, seen and erased under load | no name, photo or face data left |
| The same person registered 12 times at once | one person |
| Pages and results, 100 requests a second | no errors, 95% within 27 ms |
| Broken, empty, 6 MB and 20 MB uploads | all refused; the same photo sent 5 times is handled once |
| 10 minutes with 2 cameras | 2,400 photos at a constant 4 a second; memory does not grow (worker 570 MB, API 100 MB) |

## Failures with 2 cameras running

| Failure | Result |
|---|---|
| Worker crashes, replaced after 1 s | nothing lost; results up to **10 s** late (45 s before the [fix](#problem-found-and-fixed-recognition-stopped-for-45-seconds-when-a-worker-stopped)) |
| Worker restarts normally (1 s) | nothing lost; results up to **2.6 s** late (46 s before the fix) |
| Queue down for 16 s | 8 of 160 photos refused with 502, because an upload waits at most 10 s; none of them is processed later |
| Database down for 16 s | no upload refused, all results within 17 s |

## Problem found and fixed: recognition stopped for 45 seconds when a worker stopped

**Symptom.** With 2 cameras running, the worker was restarted, which took 1 second. Photos were still accepted, but nobody was recognised for about 45 seconds. The same happened after a crash, and when one of two workers was stopped. Nothing was lost: the photos waited in the queue and were processed late.

**Root cause.**

1. The worker did not handle SIGTERM, the normal request to stop. It ended on the spot, without leaving its Kafka consumer group.
2. Kafka then waited for that worker's session to expire before giving its cameras to another one. The default is 45 seconds.

Found in the code on the way: a new worker subscribed before it had loaded the face model, so cameras could be assigned to it before it was ready. How much that added was not measured.

**Fix.**

| Part | Change | Where |
|---|---|---|
| Normal stop | On SIGTERM or Ctrl+C the worker finishes the photo in progress and leaves the group. During an outage it stops at once, and the photo is read again later. A second signal ends it immediately. | `src/fr_worker/__main__.py`, `src/fr_worker/worker.py` |
| Crash | The session expires after 10 seconds. Not less, because a short hiccup would then look like a crash. | `src/fr_worker/deps.py` |
| Start | The worker joins the group after loading the model. | `src/fr_worker/worker.py` |

**Proof.** The two worker tests, with 2 cameras:

| | Longest wait before | Longest wait now | Lost |
|---|---|---|---|
| Restart (`restart-worker`) | 46 s | **2.6 s** | 0 |
| Crash (`crash-worker`) | 45 s | **10 s** | 0 |

Before the fix, `crash-worker` ran for 40 s and the new worker started after 10 s; now it runs for 30 s and the new worker starts after 1 s. The wait was set by the session in both cases. The other load tests were not repeated with the fix.

**Tests that guard it.** `test_another_worker_soon_takes_over` stops and kills a real worker process. `test_stopping_finishes_the_frame_in_progress`, `test_stopping_during_an_outage_does_not_wait_for_its_end` and `test_stop_signal_is_passed_on_and_a_second_one_is_final` cover the details.

**Still to know.** Nothing starts a new worker after a crash. Photos wait in the queue until somebody does.

## Other findings, not changed

1. **Face recognition is the limit**, not the API, the database or the number of people. More cameras need a faster computer or fewer photos a second.
2. **When the queue is down for more than 10 seconds, uploads are refused** with `502`. A camera has to send those photos again.
3. **The speed varied** from 3.8 to 6.8 photos a second between runs. The slowest was the repeated bad-input test, which also sends 20 MB uploads. Plan for 2 cameras to have some reserve.
4. **Some results take about 0.5 s longer** than the others even without load. The cause was not looked into.

## Mistakes in the test itself

These looked like faults of the app at first, and were corrected before the results above were taken:

- **Every registration was refused.** The test used a photo of somebody looking sideways, which the app rightly refuses as a reference photo. It now uses another person.
- **The 6 MB upload counted as a failure.** It was refused with `415`, and the test only expected `413`. Both are correct: `413` comes from the limit for the whole request, `415` from the limit for the photo.
- **Photos with 6 faces took 30 seconds.** That test started right after a worker had been stopped, so it measured the problem above. Repeated on its own, it takes 0.5 s.

Not tested: a real camera, phone alerts, recognition quality, photos held up to the camera, other computers.

Problems found before the load test are in [Problems and solutions](../docs/problems-and-solutions.md#review-of-december-2026--missed-visitors-face-data-and-reliability).

## A million visits, December 2026

The tests above ran on an empty database. These ran on one with a long history: **1,000,040 visits over 30 days, 20,004 registered people**, one face and one alert per visit, made by `history.py`. Same computer: Apple M4, 10 cores, 16 GB, Docker with 10 cores and 7.6 GB. One worker, two cameras (4 photos a second), Locust on the same computer.

**No accepted photo was lost, handled twice or misnamed** (about 17,000 photos in these runs).

### Problems found and fixed

| # | Problem | Fix | Before | After |
|---|---|---|---|---|
| 1 | The dashboard was slow: the alerts check runs every 4 s on every open screen | Indexes for alerts, cameras and the audit log (migration 0008); who was at each visit in its own table, `event_people` (0009) | Alerts 191 ms, cameras 112 ms, one person 2.2 s, a blocked group 0.64 s, People page 1.4 s | 8 ms, 6 ms, 9 ms, 38 ms, 0.56 s |
| 2 | The overview read every event of the period and counted in Python | Counted in the database, from a short summary of each event (`event_summary`, 0010); screens opened at the same time share one answer for 10 s | 30 days: 32 s | 1.7 s, then 6 ms for the next 10 s |
| 3 | Building the vector index failed: `could not resize shared memory segment` | 2 GB of shared memory for the database (`POSTGRES_SHM_SIZE`) | Failed | Built |
| 4 | An update with new indexes would have stopped the cameras while they were built | `migrate` runs first while the old version goes on working, then the new one starts ([database memory](../docs/configuration.md#database-memory)) | The vector index over visit faces: 11 to 23 minutes | No stop; 0010 took 29 s |
| 5 | The audit log was kept for ever: 6 rows and about 2.4 KB per photo, 0.45 GB a day per camera; 10 million rows are 4.8 GB | Rows older than `AUDIT_RETENTION_DAYS` (30) are deleted, never before the photos they lead to | Grows without end | 30 days |
| 6 | The worker deleted old unknown visitors and audit rows in one long pause | Rounds of at most 5 s | One long pause | See *still open* |
| 7 | Erasing a person held the history lock while it searched 10 million audit rows: every camera waited | The history is searched first; under the lock only what was saved meanwhile | Lock held for all 12 s | Lock held 0.1 to 0.35 s |
| 8 | Importing a ZIP of 500 photos used every core | The API uses 2 cores for faces (`EMBEDDING_THREADS`) | Cameras 13 s late | 1.5 s |
| 9 | Matching a face with 20,000 registered people sometimes named the wrong one: the vector index searched too narrowly | It searches at least 400 wide (`SEARCH_WIDTH`) | Right person 47 of 50 | 50 of 50, and all 100 of 100 the same as an exact search, 24 ms |
| 10 | Search by photo missed visits: a vector index over a million faces cannot reach many of them | A 64-byte fingerprint of every face (`event_face_bits`, 0010): the photo is compared with all of them, then the closest 2,000 exactly. The index over visit faces (1.3 GB) is gone | Found 92% of a person's visits, 59% of an unknown visitor's | All of them, 0.27 s (an exact search: 3.9 s) |
| 11 | With 10 analysts working, the cameras' results were late: the overview read the events' full data, which pushed the worker's data out of the database's memory, and search by photo counted all faces each time | The overview reads `event_summary` (about 60 bytes an event); the count is gone | 51 s late, at most 60 s | 0.4 s, at most 1.5 s (13 s right after the database had read the whole face table, see below) |

How the width of the vector index was chosen (20,000 people, 100 faces, the right person out of 100):

| Width (`hnsw.ef_search`) | Right | Time |
|---|---|---|
| 100 | 98 | 8.8 ms |
| 200 | 99 | 5.0 ms |
| 400 | 100 | 6.8 ms |
| 1000 | 100 | 11.7 ms |

How search by photo was chosen (a million faces, share of the visits an exact search finds):

| Method | A registered person | An unknown visitor | Half / 95% |
|---|---|---|---|
| Vector index, 500 wide | 92% | 59% | 194 / 610 ms |
| Vector index, 1,000 wide | 92% | 59% | 89 / 193 ms |
| Fingerprints, closest 1,000 | 100% | 100% | 134 / 222 ms |
| Fingerprints, closest 3,000 | 100% | 100% | 356 / 570 ms |

The fingerprints of a million faces take 172 MB and were made in 8 s; the vector index took 1.3 GB and 11 to 23 minutes. The made-up faces of the test are spread evenly, which is hard for a vector index; real faces may be easier for it, but fingerprints do not depend on that.

### Results with a million visits

| Test | What it does | Cameras' results late (half / 95%) | Other results |
|---|---|---|---|
| Each request alone | Every dashboard request 10 times | – | All under 40 ms except: People page 0.56 s (6 MB), download 0.5 s, search by photo 0.17 s |
| Screens, 50 | 50 open home pages | 0.31 / 1.1 s | Alerts 14 ms |
| Analysts, 10 | 10 people using Activity, the overview, People and search by photo, 20 screens | 0.39 / 1.04 s | Overview of 7 days 0.14 s, People page 1.1 s, search by photo 0.8 s |
| Sign-in, 100 | 100 people signing in at once | 0.25 / 0.97 s | 0.54 s each (passwords are hashed slowly on purpose) |
| Live view, 5 | 5 browsers showing the live view | 8.9 / 13.8 s | Fixed afterwards: 1.2 / 2.5 s ([below](#fixed-afterwards-live-view-deleting-people-page-cold-start)) |
| ZIP import | 500 photos in 50 folders | 0.47 / 1.5 s | 81 s for the ZIP |
| Deleting old unknown visitors | 2,500 visits a minute deleted | 0.51 / 9.1 s | No face left behind |
| Erasing a person | With 10 million audit rows (4.8 GB) | 4.2 / 7.6 s | 18 s; history locked 0.1 to 0.35 s |
| Redis stops | Killed, started again 10 s later | 9.6 / 16 s | Nothing lost, caught up in 7 s |
| Photo storage stops | Killed, started again 10 s later | 0.21 / 0.83 s | 44 of 160 uploads refused with `502`: cameras have to send them again |
| One hour | 2 cameras, 10 screens, 2 analysts | 0.24 / 2.9 s, at most 7.6 s | 14,400 photos; memory steady (API at most 700 MB, worker 560 MB) |

The screens, sign-in, live view, ZIP, deleting and storage tests ran before fixes 9 to 11, which do not touch them.

### Still open

The live view, deleting old unknown visitors, the People page and a cold database were on this list too; they are fixed: see [below](#fixed-afterwards-live-view-deleting-people-page-cold-start).

1. **One worker is close to its limit with 2 cameras.** It takes 0.15 s a photo (95%: 0.3 s), and two cameras send one every 0.25 s. When something else needs the processor, photos queue up: in the last run macOS analysed photos in the background (`mediaanalysisd`, about 1.2 cores) and 50 screens alone made the cameras 4.5 s late (0.3 s on a quiet computer). Above 2 cameras, or on a busy computer, run a second worker ([Cameras](#cameras)).
2. **Right after a restart** the cameras are still 1.4 to 1.9 s late for the first two minutes with 10 analysts (0.4 s once warm): the warm-up reads what the photos need, but the analysts' own reads come from the disk at first.
3. **Erasing a person** takes 18 s with 10 million audit rows, and the person who asked waits for it; cameras are up to 8 s late meanwhile. With audit retention a database keeps far fewer rows.
4. **Two uploads without an answer.** Right after the cold start without warm-up, the test's pretend cameras got a broken connection for two photos, while the API logged both as accepted (202, after 1.1 and 1.3 s). The cause is not found yet.

### Mistakes in these tests

These looked like faults at first, or made a result wrong, and were corrected before the results above:

- **The Mac went to sleep** for 44 minutes during the first one-hour test, on battery: 595 photos were "lost" while the test computer slept. Stay plugged in with the lid open ([README](README.md)).
- **Visit faces belonged to the wrong people.** `history.py` numbered people in the order of their names as text ("Made-up 10" before "Made-up 2"), so most visits had another person's face. Search by photo then seemed to find only a third of a visitor's visits. Fixed and measured again.
- **The erasure test emptied the history** after it: it cleaned up like the other tests, so the one-hour test after it ran on an empty database. It now keeps the history.
- **The test's own counting loaded the database:** it counted all 10 million audit rows every few seconds. It now counts only what the test added.
- **The ZIP import** had folders named after people the test does not have, so all 500 photos were refused as somebody else. Each was still looked at by the face model, so the time is right.
- **The one-hour test's audit size** was not measured in the last run: the 10 million rows of the erasure test had just been deleted, and new rows used their space. The 2.4 KB a photo above is from the run before.

### Fixed afterwards: live view, deleting, People page, cold start

The same tests again, on a new history of a million visits. During the last run macOS analysed photos in the background (`mediaanalysisd`, about 1.2 of the 10 cores), so every camera result of that run is later than on a quiet computer; compare the results of one run with each other.

| # | Problem | Why | Fix | Before | After |
|---|---|---|---|---|---|
| 12 | Five browsers on the live view made cameras 14 s late | Each browser sent its next picture as soon as it had an answer, and the API recognised them all beside the worker | All browsers share 3 pictures a second (`LIVE_VIEW_PICTURES_PER_SECOND`), and each answer says when to send the next one. While the cameras' photos are more than 2 s late (`LIVE_VIEW_CAMERA_DELAY_SECONDS`) the live view pauses; the workers write how late they are to Redis once a second | 5 browsers: 8.9 / 13.8 s, at most 14.5 s; 667 *busy* answers | 5 browsers: 1.2 / 2.5 s, at most 2.8 s, while 50 screens alone gave 4.5 / 7.0 s in the same run. Each browser gets 0.4 pictures a second, one browser alone 2.1. Paused 19 times for the cameras |
| 13 | Deleting old unknown visitors made cameras up to 12 s late | It ran inside the worker's loop, so photos waited for each round. Worse, every round also deleted *all* old unknown faces of visits that stay in one statement: 100,000 faces, 9.4 s, reading much of the 2.9 GB face table | Its own thread, beside the photos. Unknown faces 2,000 at a time, found by two small new indexes (migration 0011: 2.9 s with a million visits, 6.6 MB each; a batch now takes 16 to 22 ms). After each batch it rests as long as the batch took, and while the worker's photos wait more than 1 s it deletes nothing | 0.51 / 9.1 s, at most 12 s; 2,500 visits a minute | 0.72 / 2.3 s, at most 3.5 s; 8,500 visits a minute |
| 14 | The People page sent everybody: 6 MB for 20,000 people | One list with every person, their photos, visits and consent | 100 at a time with *Show more*; search by name on the server; photos, visits and consent counted for that page only. The person lists of Activity and of adding a face find people by name too (they also had all 20,000) | 6 MB, 0.56 s alone, 1.1 s with 10 analysts | 30 KB, 23 ms; page 100: 80 ms; a search: 23 ms; with 10 analysts 72 ms (95%: 0.5 s) |
| 15 | After a restart the cameras were 13 s late for two minutes | The database's memory was empty, and each photo waited for the disk | The database writes down what it has in memory and reads it in again when it starts (`pg_prewarm`, loaded by both Compose files, installed by migration 0012). A starting worker reads in the registered faces with their index, and the indexes each new visit is added to, while its face model loads: 0.5 GB in about 1 s (`WORKER_WARM_UP`) | Measured twice: 6.9 / 9.4 s, at most 10.6 s; and 10.7 / 12.6 s, at most 13.4 s | 1.4 / 3.2 s, at most 4.3 s; and 1.9 / 3.4 s, at most 4.0 s |

For the cold start the test stops the database and empties Docker's file cache (`drop_caches`, in a container that may do so), as a reboot would, then runs 10 analysts and 2 cameras for two minutes: once with nothing warmed up, once as installed.

Found while checking the pages in a browser: **History** of a person in the People list sometimes showed an empty Activity list. Clearing the filters and opening the tab each loaded it, at the same time, and the second asked for the rows after the first one's. Only the newest load is shown now.

### Mistakes in the second round

- **The first run of these tests had no visits.** It started with the camera tests `smoke` and `normal`, which empty the history, so the tests after them ran with 20,000 people and no visits: the numbers looked very good and meant nothing. They were thrown away and the history made again; the [README](README.md) now says to run the camera tests before `big-history`.
- **The first cold start was not cold.** It restarted the database but left Docker's file cache full, and the cameras were on time with and without warming up, which showed nothing. It now empties that cache too.
- **The first deleting thread deleted as fast as it could:** 11,300 visits a minute, and the cameras were up to 25 s late, worse than before. It now rests after each batch and waits while the photos are late.
- **A busy computer:** see above; the last run is compared only with itself.
