from __future__ import annotations

import threading
import time

import pytest
from fastapi.testclient import TestClient

from fr_ingest import health
from fr_ingest.app import create_app
from fr_ingest.deps import get_app_settings
from test_identities_api import _settings


@pytest.mark.unit
def test_health_names_what_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    app = create_app()
    calls: list[str] = []
    checks = {"database": lambda: calls.append("db"), "queue": lambda: 1 / 0}
    app.dependency_overrides[health.get_health_checks] = lambda: checks
    client = TestClient(app)
    response = client.get("/healthz")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"database": "ok", "queue": "failed"}}

    checks["queue"] = lambda: None
    assert client.get("/healthz").status_code == 503  # remembered for a moment
    assert calls == ["db"]
    now = time.monotonic()
    monkeypatch.setattr(health.time, "monotonic", lambda: now + health.CACHE_SECONDS + 1)
    response = client.get("/healthz")
    assert (response.status_code, response.json()["status"]) == (200, "ok")


@pytest.mark.unit
def test_a_missing_worker_is_shown_but_photos_are_still_accepted() -> None:
    app = create_app()
    app.dependency_overrides[health.get_health_checks] = lambda: {"queue": lambda: None, "worker": lambda: 1 / 0}
    response = TestClient(app).get("/healthz")
    assert (response.status_code, response.json()["status"]) == (200, "degraded")
    assert health.overall({"queue": "failed", "worker": "failed"}) == "unavailable"
    metrics = TestClient(app).get("/metrics").text
    assert 'fr_part_works{part="queue"} 1.0' in metrics and 'fr_part_works{part="worker"} 0.0' in metrics


@pytest.mark.unit
def test_callers_do_not_queue_behind_a_check_that_hangs() -> None:
    reporter, release, running = health.HealthReporter(), threading.Event(), threading.Event()
    assert reporter.report({"queue": lambda: None}) == {"queue": "ok"}
    reporter._valid_until = 0.0

    def hang() -> None:
        running.set()
        release.wait(10)

    slow = threading.Thread(target=reporter.report, args=({"queue": hang},))
    slow.start()
    assert running.wait(5)
    started = time.monotonic()
    assert reporter.report({"queue": hang}) == {"queue": "ok"}  # the previous result
    assert time.monotonic() - started < 0.5
    release.set()
    slow.join()


@pytest.mark.unit
def test_a_check_that_hangs_counts_as_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "CHECK_TIMEOUT_S", -0.8)
    started = time.monotonic()
    assert health.run_checks({"slow": lambda: time.sleep(1.5), "fast": lambda: None}) == {"slow": "failed", "fast": "ok"}
    assert time.monotonic() - started < 1


@pytest.mark.unit
def test_nothing_listening_is_reported_for_every_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(health, "CHECK_TIMEOUT_S", 1)
    app = create_app()
    nowhere = "127.0.0.1:59999"
    settings = _settings(
        DATABASE_URL=f"postgresql+psycopg://app:secret@{nowhere}/app", REDIS_URL=f"redis://{nowhere}/0",
        KAFKA_BROKERS=nowhere, S3_ENDPOINT=f"http://{nowhere}",
    )
    app.dependency_overrides[get_app_settings] = lambda: settings
    response = TestClient(app).get("/healthz")
    assert response.status_code == 503
    assert set(response.json()["checks"].values()) == {"failed"}
    assert set(response.json()["checks"]) == {"database", "redis", "queue", "storage", "worker"}
    assert "secret" not in response.text
