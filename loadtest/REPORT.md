# Load test results, 18 December 2026

Apple M4 with 10 cores and 16 GB, commit `9ddb5a3`, 1280x720 photos, one worker unless noted. Locust 2.48.0 ran on the same computer, next to other programs. A camera sends 2 photos a second. Every test ran once; tests that had a mistake in them were corrected and repeated.

**No accepted photo was lost, handled twice or misnamed** (about 7,700 photos). One worker handles **6 to 7 photos a second, which is 3 cameras**.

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
