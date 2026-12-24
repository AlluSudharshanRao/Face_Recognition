"""How late the cameras' photos are, so that the live view can wait while the cameras are behind.

Each worker writes, about once a second, how long its photos waited in the queue: the longest wait since
it last wrote. The API reads the latest of every worker. A worker that has written nothing for
``FRESH_SECONDS`` does not count: it has nothing to do, or it is gone.

Problems with Redis never stop either side: the worker goes on with its photos, and the API takes the
cameras as on time.
"""

from __future__ import annotations

import logging
import os
import socket
import threading
import time
from typing import Any

import redis
from redis.exceptions import RedisError

from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.camera_lag")

KEY = "fr:cameras:late"
FRESH_SECONDS = 15.0
_EVERY_SECONDS = 1.0
# Entries of workers that stopped long ago are removed by whoever reads them.
_FORGET_SECONDS = 300.0


def _client(settings: AppSettings) -> Any:
    # Short: a Redis that hangs must not hold up a camera's photo or a live picture.
    return redis.Redis.from_url(settings.redis_url, socket_connect_timeout=1, socket_timeout=1)


class Reporter:
    """In a worker: call ``photo_done`` after each photo with the time it was put in the queue."""

    def __init__(self, settings: AppSettings, *, client: Any = None, name: str | None = None) -> None:
        self._redis = client if client is not None else _client(settings)
        self._name = name or f"{socket.gethostname()}:{os.getpid()}"
        self._worst = 0.0
        self._shown = float("-inf")
        self._last = 0.0

    @property
    def late_seconds(self) -> float:
        """How long this worker's photos waited lately: what it showed last, or more since."""
        return max(self._last, self._worst)

    def photo_done(self, queued_at_ms: int | None, *, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if queued_at_ms:
            self._worst = max(self._worst, now - queued_at_ms / 1000)
        if now - self._shown < _EVERY_SECONDS:
            return
        self._shown = now
        late, self._worst = max(0.0, self._worst), 0.0
        self._last = late
        try:
            self._redis.hset(KEY, self._name, f"{late:.3f} {now:.3f}")
        except RedisError as exc:
            logger.warning("could not show how late the cameras are (%s)", type(exc).__name__)

    def close(self) -> None:
        try:
            self._redis.hdel(KEY, self._name)
        except RedisError:
            pass
        self._redis.close()


class Watch:
    """In the API: how many seconds the cameras' photos are behind, read again at most once a second."""

    def __init__(self, settings: AppSettings, *, client: Any = None) -> None:
        self._settings = settings
        self._redis = client
        self._lock = threading.Lock()
        self._read_at = float("-inf")
        self._late = 0.0

    def late_seconds(self, *, now: float | None = None) -> float:
        now = time.time() if now is None else now
        with self._lock:
            if now - self._read_at < _EVERY_SECONDS:
                return self._late
            self._read_at = now
            self._late = self._read(now)
            return self._late

    def _read(self, now: float) -> float:
        if self._redis is None:
            self._redis = _client(self._settings)
        try:
            entries = self._redis.hgetall(KEY)
        except RedisError as exc:
            logger.warning("could not see how late the cameras are (%s); taking them as on time", type(exc).__name__)
            return 0.0
        late, gone = 0.0, []
        for name, value in entries.items():
            try:
                seconds, written = (float(part) for part in value.split())
            except (AttributeError, TypeError, ValueError):
                gone.append(name)
                continue
            if now - written > _FORGET_SECONDS:
                gone.append(name)
            elif now - written <= FRESH_SECONDS:
                late = max(late, seconds)
        if gone:
            try:
                self._redis.hdel(KEY, *gone)
            except RedisError:
                pass
        return late
