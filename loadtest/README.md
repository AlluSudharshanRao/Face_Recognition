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

Everything takes about 35 minutes. Name tests to run only those, for example `smoke cameras`; `--help` lists them. Leave the computer alone meanwhile, and plugged in.

Results go to `loadtest/results/` (not in git): `results.json`, and per test a `report.html` by Locust. Locust's times are for the *upload* only, because the app answers before the face is recognised. The time until the result is `delay_p50` / `delay_p95` in `results.json`.

The copy runs without [request limits](../docs/configuration.md#request-limits), because all pretend cameras share one address. `tests/integration/test_flood.py` tests the limits.

## What it uses

- `photos.py` makes the photos and clips from the group photo of six people in the insightface package. Four get registered, two stay strangers. The model names every photo correctly when idle, so a wrong name under load is a fault of the app.
- `locustfile.py` has the cameras, visitors, video clips, page readers, registrations and bad uploads. Cameras send on a fixed schedule and do not wait for answers.

It says nothing about how well your visitors are recognised; that needs photos from your own camera.
