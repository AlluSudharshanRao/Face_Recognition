"""Shows that the worker is alive, and ends it when it hangs, so that it can be started again."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from typing import Any

import redis
from redis.exceptions import RedisError

from fr_core.observability.metrics import record_worker_alive
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.heartbeat")

WORKER_KEY = "fr:worker:alive"
ALIVE_SECONDS = 60  # a worker that is busy with one photo for longer counts as missing
_EVERY_SECONDS = 10
# Longer than any single step may take: between retries of a frame the worker shows signs of life.
STUCK_SECONDS = 300
EXIT_CODE = 70


def worker_is_alive(client: Any) -> bool:
    return bool(client.exists(WORKER_KEY))


class Heartbeat:
    """Call ``beat`` from the loop that does the work, so that it stops when the work stops."""

    def __init__(
        self, settings: AppSettings, *, stuck_seconds: float = STUCK_SECONDS, give_up: Callable[[int], Any] = os._exit,
    ) -> None:
        self._settings = settings
        self._stuck_seconds = stuck_seconds
        self._give_up = give_up
        self._last = time.monotonic()
        self._shown = float("-inf")
        self._ended = threading.Event()
        # Short: a Redis that hangs must not hold up the work.
        self._redis = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)

    def start(self) -> None:
        self._last = time.monotonic()
        threading.Thread(target=self._watch, name="heartbeat", daemon=True).start()

    def stop(self) -> None:
        self._ended.set()
        self._redis.close()

    def beat(self) -> None:
        self._last = time.monotonic()
        if self._last - self._shown < _EVERY_SECONDS:
            return
        self._shown = self._last
        record_worker_alive(self._settings)
        try:
            self._redis.set(WORKER_KEY, "1", ex=ALIVE_SECONDS)
        except RedisError as exc:
            logger.warning("could not show that the worker is alive (%s)", type(exc).__name__)

    def _watch(self) -> None:
        while not self._ended.wait(min(5.0, self._stuck_seconds / 5)):
            if time.monotonic() - self._last > self._stuck_seconds:
                logger.critical("the worker has been stuck for %.0f s; ending it", self._stuck_seconds)
                self._give_up(EXIT_CODE)  # a thread that hangs cannot be stopped in any gentler way
                return
