"""The live view gives way to the cameras, and its browsers share its pictures a second."""

from __future__ import annotations

import io
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

from fr_core import camera_lag
from fr_ingest import dashboard


class _Redis:
    """Just the hash commands that camera_lag uses."""

    def __init__(self, *, broken: bool = False) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.broken = broken
        self.writes = 0

    def _check(self) -> None:
        if self.broken:
            raise RedisConnectionError("down")

    def hset(self, key: str, field: str, value: str) -> None:
        self._check()
        self.writes += 1
        self.hashes.setdefault(key, {})[field] = value

    def hgetall(self, key: str) -> dict[str, str]:
        self._check()
        return dict(self.hashes.get(key, {}))

    def hdel(self, key: str, *fields: str) -> None:
        self._check()
        for field in fields:
            self.hashes.get(key, {}).pop(field, None)

    def close(self) -> None:
        pass


class _Late:
    def __init__(self, seconds: float = 0.0) -> None:
        self.seconds = seconds

    def late_seconds(self) -> float:
        return self.seconds


def _settings(rate: float = 3.0, delay: float = 2.0) -> Any:
    return SimpleNamespace(live_view_pictures_per_second=rate, live_view_camera_delay_seconds=delay)


@pytest.mark.unit
def test_a_worker_shows_the_longest_wait_of_its_photos_once_a_second() -> None:
    redis = _Redis()
    reporter = camera_lag.Reporter(None, client=redis, name="w1")  # type: ignore[arg-type]
    reporter.photo_done(97_000, now=100.0)  # waited 3 s: shown at once
    assert redis.hashes[camera_lag.KEY]["w1"] == "3.000 100.000"
    reporter.photo_done(99_500, now=100.2)  # within the second: only remembered
    reporter.photo_done(95_000, now=100.5)  # 5.5 s
    assert redis.writes == 1
    reporter.photo_done(100_900, now=101.1)  # the worst since the last write is shown
    assert redis.hashes[camera_lag.KEY]["w1"] == "5.500 101.100"
    assert reporter.late_seconds == 5.5  # what the worker's own deleting looks at
    reporter.photo_done(94_000, now=101.3)  # not shown yet, but known at once
    assert reporter.late_seconds == pytest.approx(7.3)
    reporter.photo_done(None, now=102.2)  # the 7.3 s is shown
    reporter.photo_done(None, now=103.25)  # nothing waiting
    assert redis.hashes[camera_lag.KEY]["w1"] == "0.000 103.250" and reporter.late_seconds == 0.0
    reporter.photo_done(104_000, now=103.5)  # a clock ahead of the queue's does not make a wait below 0
    reporter.photo_done(None, now=104.3)
    assert redis.hashes[camera_lag.KEY]["w1"] == "0.000 104.300"
    reporter.close()
    assert "w1" not in redis.hashes[camera_lag.KEY]


@pytest.mark.unit
def test_the_api_takes_the_latest_of_each_worker_and_forgets_stopped_ones() -> None:
    redis = _Redis()
    redis.hashes[camera_lag.KEY] = {
        "on time": "0.300 1000", "behind": "7.000 995", "stopped a while ago": "60.000 900",
        "gone long ago": "60.000 100", "not a number": "x",
    }
    watch = camera_lag.Watch(None, client=redis)  # type: ignore[arg-type]
    assert watch.late_seconds(now=1000.0) == 7.0
    assert set(redis.hashes[camera_lag.KEY]) == {"on time", "behind", "stopped a while ago"}
    redis.hashes[camera_lag.KEY]["behind"] = "0.100 1000.5"
    assert watch.late_seconds(now=1000.5) == 7.0  # read again at most once a second
    assert watch.late_seconds(now=1001.0) == 0.3


@pytest.mark.unit
def test_without_redis_the_cameras_count_as_on_time_and_photos_go_on() -> None:
    redis = _Redis(broken=True)
    assert camera_lag.Watch(None, client=redis).late_seconds(now=10.0) == 0.0  # type: ignore[arg-type]
    reporter = camera_lag.Reporter(None, client=redis, name="w")  # type: ignore[arg-type]
    reporter.photo_done(1_000, now=10.0)
    reporter.close()


@pytest.mark.unit
def test_the_live_view_waits_while_the_cameras_are_behind() -> None:
    share = dashboard.LiveShare(_Late(2.5))
    with pytest.raises(HTTPException) as refused:
        share.take("a", _settings(delay=2.0), now=0.0)
    assert refused.value.status_code == 503 and refused.value.headers == {"Retry-After": "2"}
    assert "cameras" in refused.value.detail and "2.5 s behind" in refused.value.detail
    share.cameras = _Late(1.9)
    assert share.take("a", _settings(delay=2.0), now=0.0) == 1


@pytest.mark.unit
def test_the_browsers_share_the_pictures_a_second() -> None:
    share, settings = dashboard.LiveShare(_Late()), _settings(rate=2.0)
    assert share.take("a", settings, now=10.0) == 1
    assert share.take("b", settings, now=10.1) == 2
    with pytest.raises(HTTPException) as busy:  # both of the second's pictures are taken
        share.take("c", settings, now=10.2)
    assert busy.value.status_code == 503 and "busy" in busy.value.detail and busy.value.headers == {"Retry-After": "1"}
    assert share.take("a", settings, now=10.8) == 3  # c is counted: it is waiting for its turn
    # Each waits for its share: with 3 browsers and 2 pictures a second, 1.5 s after it sent its picture.
    assert share.next_in_ms(3, settings, spent_s=0.3) == 1200
    assert share.next_in_ms(3, settings, spent_s=2.0) == 0
    # After 5 s without a picture, a browser has closed the live view and no longer has a share.
    assert share.take("a", settings, now=16.0) == 1


@pytest.mark.unit
def test_a_long_pause_saves_up_no_more_than_a_second_of_pictures() -> None:
    share, settings = dashboard.LiveShare(_Late()), _settings(rate=3.0)
    for i in range(3):
        share.take(f"v{i}", settings, now=100.0)
    with pytest.raises(HTTPException):
        share.take("v3", settings, now=100.0)


@pytest.mark.unit
def test_a_live_answer_says_when_to_send_the_next_picture(monkeypatch: pytest.MonkeyPatch) -> None:
    from test_dashboard_page import ADMIN, JPEG, _Setup

    monkeypatch.setattr(dashboard, "_live_share", dashboard.LiveShare(_Late()))
    monkeypatch.setattr(dashboard, "_read_photo", lambda _frame, _settings: b"photo")
    monkeypatch.setattr(dashboard, "_recognise", lambda _photo, _settings: {"faces": []})
    client = _Setup(LIVE_VIEW_PICTURES_PER_SECOND=2.0).client
    for viewer in ("one", "two"):
        answer = client.post("/dashboard/api/live", headers=ADMIN, data={"viewer": viewer},
                             files={"frame": ("l.jpg", io.BytesIO(JPEG), "image/jpeg")})
        assert answer.status_code == 200
    # Two live views at 2 pictures a second: each sends one a second.
    assert 800 < answer.json()["next_in_ms"] <= 1000
    dashboard._live_share.cameras = _Late(30.0)
    paused = client.post("/dashboard/api/live", headers=ADMIN, data={"viewer": "one"},
                         files={"frame": ("l.jpg", io.BytesIO(JPEG), "image/jpeg")})
    assert paused.status_code == 503 and paused.headers["retry-after"] == "2" and "cameras" in paused.json()["detail"]
    too_long = client.post("/dashboard/api/live", headers=ADMIN, data={"viewer": "x" * 65},
                           files={"frame": ("l.jpg", io.BytesIO(JPEG), "image/jpeg")})
    assert too_long.status_code == 422
