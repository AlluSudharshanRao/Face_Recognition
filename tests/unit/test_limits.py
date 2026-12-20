"""Nobody can flood the API or keep guessing the admin token, and cameras do not notice the limits."""

from __future__ import annotations

import json
import logging
import threading
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fr_ingest.app import create_app
from fr_ingest.deps import get_app_settings, get_idempotency_store, get_kafka_producer, get_s3_client
from fr_ingest.idempotency import InMemoryIdempotencyStore
from fr_ingest.limits import _MAX_SENDERS, Allowances, client_address
from fr_ingest.logging_setup import JsonLogFormatter
from fr_ingest.video import VideoSample
from test_identities_api import _settings
from test_ingest_endpoint import _FakeProducer, _FakeS3

pytestmark = pytest.mark.unit

PHOTO = b"\xff\xd8\xff\xd9"


class _Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


def _app(clock: _Clock | None = None, **settings: object):
    app = create_app()
    configured = _settings(**settings)
    app.state.allowances = Allowances(clock or _Clock())
    app.state.producer = _FakeProducer()
    app.dependency_overrides[get_app_settings] = lambda: configured
    app.dependency_overrides[get_s3_client] = _FakeS3
    app.dependency_overrides[get_kafka_producer] = lambda: app.state.producer
    app.dependency_overrides[get_idempotency_store] = InMemoryIdempotencyStore
    return app


def _from(app, address: str) -> TestClient:
    return TestClient(app, client=(address, 50000))


def _send(client: TestClient, device: str = "door", **headers: str):
    return client.post(
        "/ingest/frame", data={"device_id": device, "camera_name": "c", "timestamp_ms": 1710000000000},
        files={"frame": ("f.jpg", PHOTO, "image/jpeg")}, headers=headers,
    )


def test_allowance_comes_back_evenly() -> None:
    clock = _Clock()
    allowances = Allowances(clock)
    assert [allowances.take("a", 60) for _ in range(60)] == [0] * 60
    assert allowances.take("a", 60) == pytest.approx(1)
    assert allowances.take("b", 60) == 0  # somebody else is not affected
    clock.now += 0.9
    assert allowances.take("a", 60) == pytest.approx(0.1)  # asking again does not make it longer
    clock.now += 0.2
    assert allowances.take("a", 60) == 0
    assert allowances.take("a", 60) > 0
    clock.now += 3600  # a long pause does not save up more than a minute's worth
    assert sum(allowances.take("a", 60) == 0 for _ in range(100)) == 60


def test_zero_means_no_limit() -> None:
    allowances = Allowances(_Clock())
    allowances.charge("a", 0, 1000)
    assert not any(allowances.take("a", 0) for _ in range(1000))


def test_many_senders_do_not_fill_the_memory() -> None:
    allowances = Allowances(_Clock())
    for number in range(_MAX_SENDERS + 500):
        allowances.take(number, 60)
    assert len(allowances._senders) == _MAX_SENDERS


def test_simultaneous_requests_cannot_get_more() -> None:
    allowances, granted = Allowances(_Clock()), []

    def ask() -> None:
        granted.extend(allowances.take("a", 100) == 0 for _ in range(100))

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sum(granted) == 100


def test_a_flood_is_refused_and_others_are_not_affected() -> None:
    clock = _Clock()
    app = _app(clock, RATE_LIMIT_REQUESTS=5)
    flooder, camera = _from(app, "203.0.113.9"), _from(app, "192.168.1.20")
    assert [flooder.get("/nothing").status_code for _ in range(7)] == [404] * 5 + [429] * 2
    refused = _send(flooder)
    assert (refused.status_code, refused.headers["retry-after"]) == (429, "12")
    assert "try again in 12 s" in refused.json()["detail"]
    assert app.state.producer.records == []
    assert _send(camera).status_code == 202
    # Monitoring must keep seeing the service during a flood.
    assert flooder.get("/metrics").status_code == 200
    clock.now += 12
    assert _send(flooder).status_code == 202


def test_a_flood_is_refused_before_its_photos_are_read() -> None:
    client = _from(_app(RATE_LIMIT_REQUESTS=1), "203.0.113.9")
    client.get("/nothing")
    pieces = 0

    def body():
        nonlocal pieces
        for _ in range(5):
            pieces += 1
            yield b"x" * 100_000

    head = {"Content-Type": "multipart/form-data; boundary=b"}
    assert client.post("/ingest/frame", content=body(), headers=head).status_code == 429
    assert pieces <= 1  # the test client hands over one piece before it listens


def test_one_camera_cannot_take_everything() -> None:
    client = _from(_app(RATE_LIMIT_PHOTOS=3), "192.168.1.20")
    assert [_send(client, "broken").status_code for _ in range(5)] == [202] * 3 + [429] * 2
    assert _send(client, " broken ").status_code == 429  # the same device, written differently
    assert _send(client, "door").status_code == 202


def test_nobody_can_use_up_the_allowance_of_somebody_elses_camera() -> None:
    app = _app(RATE_LIMIT_PHOTOS=2)
    stranger, camera = _from(app, "203.0.113.9"), _from(app, "192.168.1.20")
    assert [_send(stranger, "door").status_code for _ in range(3)] == [202, 202, 429]
    assert _send(camera, "door").status_code == 202


def test_a_camera_at_normal_speed_is_never_refused() -> None:
    clock = _Clock()
    client = _from(_app(clock), "192.168.1.20")  # with the default limits
    for _ in range(400):  # more than the allowance for one minute
        assert _send(client).status_code == 202
        clock.now += 0.5


def test_a_video_counts_as_its_photos(monkeypatch: pytest.MonkeyPatch) -> None:
    clock, sampled = _Clock(), []

    def sample(*_args, **_options) -> VideoSample:
        sampled.append(1)
        return VideoSample(frames=[(i * 500, PHOTO) for i in range(8)], duration_ms=4000, interval_ms=500, complete=True)

    monkeypatch.setattr("fr_ingest.app.sample_video", sample)
    client = _from(_app(clock, RATE_LIMIT_PHOTOS=10), "192.168.1.20")

    def send_clip():
        return client.post(
            "/ingest/video", data={"device_id": "door", "camera_name": "c", "timestamp_ms": 1710000000000},
            files={"video": ("v.mp4", b"clip", "video/mp4")},
        )

    assert send_clip().status_code == 202  # 2 of 10 are left
    assert send_clip().status_code == 202  # accepted as a whole: 6 too many
    assert (send_clip().status_code, _send(client).status_code, len(sampled)) == (429, 429, 2)
    clock.now += 43  # 7 photos' worth
    assert _send(client).status_code == 202


def test_guessing_the_admin_token_is_stopped() -> None:
    clock = _Clock()
    app = _app(clock, RATE_LIMIT_ADMIN_FAILURES=3)
    guesser, owner = _from(app, "203.0.113.9"), _from(app, "192.168.1.20")

    def ask(client: TestClient, token: str) -> int:
        return client.get("/identities/not-an-id", headers={"X-Admin-Token": token}).status_code

    # 422: the token was right, and the id is not one.
    assert [ask(guesser, f"guess-{i}") for i in range(5)] == [401] * 3 + [429] * 2
    assert ask(guesser, "test-admin") == 429  # or the right guess would still show
    other_header = guesser.get("/identities/not-an-id", headers={"Authorization": "Bearer test-admin"})
    assert other_header.status_code == 429
    assert ask(owner, "test-admin") == 422
    clock.now += 21
    assert ask(guesser, "test-admin") == 422


def test_the_right_admin_token_is_not_counted() -> None:
    client = _from(_app(RATE_LIMIT_ADMIN_FAILURES=2), "192.168.1.20")
    codes = [client.get("/identities/x", headers={"X-Admin-Token": "test-admin"}).status_code for _ in range(10)]
    assert codes == [422] * 10
    # Forgetting the token is not a guess either.
    assert [client.get("/identities").status_code for _ in range(10)] == [401] * 10


def test_which_requests_count_as_one_sender() -> None:
    def address(host: str | None) -> str:
        return client_address(SimpleNamespace(client=host and SimpleNamespace(host=host)))

    assert address("203.0.113.9") == address("::ffff:203.0.113.9") == "203.0.113.9"
    assert address("2001:db8:1:2:3::4") == address("2001:db8:1:2:ffff::1") == "2001:db8:1:2::/64"
    assert address("2001:db8:1:3::4") != address("2001:db8:1:2::4")
    assert address("fe80::1%en0") == "fe80::/64"
    assert (address("testclient"), address(None)) == ("testclient", "unknown")


def test_a_flood_does_not_fill_the_log(caplog: pytest.LogCaptureFixture) -> None:
    clock = _Clock()
    allowances = Allowances(clock)
    with caplog.at_level(logging.WARNING, "fr_ingest.limits"):
        for _ in range(100):
            allowances.take(("address", "203.0.113.9"), 1)
        assert len(caplog.records) == 1
        clock.now += 59
        allowances.take(("address", "203.0.113.9"), 1)
        assert len(caplog.records) == 1
        for _ in range(3):
            clock.now += 60
            allowances.take(("address", "203.0.113.9"), 1)
            allowances.take(("address", "203.0.113.9"), 1)
        assert len(caplog.records) == 4
    assert json.loads(JsonLogFormatter().format(caplog.records[0]))["sender"] == ["address", "203.0.113.9"]
