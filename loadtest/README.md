# Load test

Shows how many cameras this computer can handle, and whether anything is lost or misnamed when it is busy. [Locust](https://locust.io) plays the cameras; `run.py` starts the app, breaks things on purpose and checks the database afterwards. Results: [REPORT.md](REPORT.md).

Your own app and data are not touched. The test starts a second copy with its own services (Compose project `fr-loadtest`), other ports and an empty database, and removes all of it at the end. Your own app can keep running, but it uses the same processor.

## Run it

Needs Docker, the project's `.venv` with `.[test,ml]`, and the images of the normal stack. Locust gets an environment of its own:

```bash
python3.11 -m venv .venv-load && .venv-load/bin/pip install locust==2.48.0
```

```bash
.venv/bin/python loadtest/run.py --locust .venv-load/bin/locust
```

Give `--locust` as a full path when you run `run.py` from another folder. Name tests to run only those, for example `smoke cameras`; `--help` lists them. Leave the computer alone meanwhile, plugged in and with its lid open: a Mac on battery goes to sleep even while the test runs, and the test then reports photos as lost (see the [report](REPORT.md#mistakes-in-these-tests)).

The camera tests take about 35 minutes. The tests of a large history need about 3 hours more, 8 GB for Docker and 30 GB of disk:

| Test | What it does |
|---|---|
| `big-history` | Fills the database with a million visits over 30 days from 20 cameras, 20,000 people and 100,000 unknown visitors (`history.py`). Run it first; the tests below use it. The camera tests above start with an empty history: run them before it, or in another run |
| `dashboard-alone` | Each dashboard request 10 times on its own; naming people with the vector index, and search by photo with fingerprints, each against an exact search |
| `screens`, `analysts` | 50 control-room screens; 10 people looking into the history, with 20 screens. Cameras send meanwhile |
| `cold-start` | `analysts` right after the database restarted with its memory emptied: once without warming up, once as installed |
| `sign-in` | 100 people signing in at once |
| `live-view`, `zip-import` | 1, then 5 browsers on the live view, sending as the page does; a ZIP of 500 photos |
| `delete-strangers` | The worker deletes the unknown visitors older than 20 days (a third of them) while cameras send |
| `erase-at-scale` | Erasing a person with 10 million audit rows, while cameras send; how long results had to wait |
| `more-failures` | Redis and the photo storage stop for 16 s |
| `soak` | An hour of 2 cameras, 10 screens and 2 analysts: memory, and how fast the database grows |

Results go to `loadtest/results/` (not in git): `results.json`, and per test a `report.html` by Locust. Locust's times are for the *upload* only, because the app answers before the face is recognised. The time until the result is `delay_p50` / `delay_p95` in `results.json`.

The copy runs without [request limits](../docs/configuration.md#request-limits), because all pretend cameras share one address. `tests/integration/test_flood.py` tests the limits.

## What it uses

- `photos.py` makes the photos and clips from the group photo of six people in the insightface package. Four get registered, two stay strangers. The model names every photo correctly when idle, so a wrong name under load is a fault of the app.
- `history.py` makes the large history: faces made up from random numbers, so that each person's sightings are about as alike as photos of one person (0.7), and different people are not alike at all. For a vector index (HNSW) such faces are hard: it could not reach many of them (see the report). Real faces are less evenly spread; that has not been measured.
- `locustfile.py` has the cameras, visitors, video clips, page readers, registrations and bad uploads. Cameras send on a fixed schedule and do not wait for answers.

It says nothing about how well your visitors are recognised; that needs photos from your own camera.
