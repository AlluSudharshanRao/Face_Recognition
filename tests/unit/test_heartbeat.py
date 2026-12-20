from __future__ import annotations

import subprocess
import sys
import time
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from redis.exceptions import ConnectionError as RedisDown

from fr_core import heartbeat
from fr_core.heartbeat import Heartbeat, worker_is_alive

SETTINGS = SimpleNamespace(redis_url="redis://127.0.0.1:1/0", metrics_enabled=False)


@pytest.mark.unit
def test_a_worker_that_works_is_left_alone() -> None:
    given_up = MagicMock()
    beat = Heartbeat(SETTINGS, stuck_seconds=0.5, give_up=given_up)
    beat._redis = MagicMock()
    beat.start()
    for _ in range(10):
        beat.beat()
        time.sleep(0.1)
    beat.stop()
    time.sleep(0.7)
    given_up.assert_not_called()  # also not after it stopped normally
    beat._redis.set.assert_called_once_with(heartbeat.WORKER_KEY, "1", ex=heartbeat.ALIVE_SECONDS)


@pytest.mark.unit
def test_redis_being_down_does_not_stop_the_work(caplog: pytest.LogCaptureFixture) -> None:
    beat = Heartbeat(SETTINGS)
    beat._redis = MagicMock()
    beat._redis.set.side_effect = RedisDown("down")
    beat.beat()
    assert "could not show" in caplog.text


@pytest.mark.unit
def test_a_stuck_worker_ends_itself() -> None:
    """In a process of its own, because it really ends."""
    code = (
        "import time; from types import SimpleNamespace; from fr_core.heartbeat import Heartbeat\n"
        f"Heartbeat(SimpleNamespace(**{vars(SETTINGS)!r}), stuck_seconds=0.3).start()\ntime.sleep(20)"
    )
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30)
    assert done.returncode == heartbeat.EXIT_CODE and "stuck" in done.stderr
    assert time.monotonic() - started < 15


@pytest.mark.unit
def test_alive_means_the_sign_has_not_expired() -> None:
    client = MagicMock()
    client.exists.side_effect = [1, 0]
    assert (worker_is_alive(client), worker_is_alive(client)) == (True, False)
