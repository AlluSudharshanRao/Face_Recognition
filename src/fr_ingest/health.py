"""Health of everything the API needs to accept a frame, and of the worker that recognises it."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import redis
from fastapi import Depends
from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from fr_core.heartbeat import worker_is_alive
from fr_core.observability.metrics import record_health
from fr_core.settings import AppSettings
from fr_ingest.deps import get_app_settings, get_kafka_producer, get_s3_client

logger = logging.getLogger("fr_ingest.health")

CHECK_TIMEOUT_S = 3
# Anybody can call /healthz, so it must not be a way to keep the dependencies busy.
CACHE_SECONDS = 5.0
# Without it photos are still accepted, and wait in the queue.
WORKER = "worker"

Checks = dict[str, Callable[[], Any]]

_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="health")


def _check_database(url: str) -> None:
    # A connection of its own: the shared pool may be busy, and has no connect timeout.
    engine = create_engine(url, poolclass=NullPool, connect_args={"connect_timeout": CHECK_TIMEOUT_S})
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))


def _check_redis(url: str) -> None:
    with redis.Redis.from_url(
        url, socket_connect_timeout=CHECK_TIMEOUT_S, socket_timeout=CHECK_TIMEOUT_S,
    ) as client:
        client.ping()


def _check_worker(url: str) -> None:
    with redis.Redis.from_url(
        url, socket_connect_timeout=CHECK_TIMEOUT_S, socket_timeout=CHECK_TIMEOUT_S,
    ) as client:
        if not worker_is_alive(client):
            raise RuntimeError("no worker has shown a sign of life")


def get_health_checks(
    settings: AppSettings = Depends(get_app_settings),
    s3: Any = Depends(get_s3_client),
    producer: Any = Depends(get_kafka_producer),
) -> Checks:
    return {
        "database": lambda: _check_database(settings.database_url),
        "redis": lambda: _check_redis(settings.redis_url),
        "queue": lambda: producer.list_topics(timeout=CHECK_TIMEOUT_S),
        "storage": lambda: s3.head_bucket(Bucket=settings.s3_bucket_raw),
        WORKER: lambda: _check_worker(settings.redis_url),
    }


def run_checks(checks: Checks) -> dict[str, str]:
    """Run all checks side by side; one that hangs counts as failed."""
    futures = {name: _pool.submit(check) for name, check in checks.items()}
    deadline = time.monotonic() + CHECK_TIMEOUT_S + 1
    results: dict[str, str] = {}
    for name, future in futures.items():
        try:
            future.result(timeout=max(0.0, deadline - time.monotonic()))
            results[name] = "ok"
        except Exception as exc:
            future.cancel()
            # Details go to the log only: error texts can contain addresses and user names.
            logger.warning("health check failed: %s (%s)", name, type(exc).__name__, exc_info=exc)
            results[name] = "failed"
    record_health(results)
    return results


def overall(results: dict[str, str]) -> str:
    broken = {name for name, result in results.items() if result != "ok"}
    if not broken:
        return "ok"
    return "degraded" if broken == {WORKER} else "unavailable"


class HealthReporter:
    """Remembers the last result for a few seconds.

    While one caller runs the checks, others get the previous result: if they all waited for a
    check that hangs, they would use up the threads that uploads need too.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._results: dict[str, str] = {}
        self._valid_until = 0.0

    def report(self, checks: Checks) -> dict[str, str]:
        if self._lock.acquire(blocking=not self._results):  # nothing to show before the first run
            try:
                if time.monotonic() >= self._valid_until:
                    self._results = run_checks(checks)
                    self._valid_until = time.monotonic() + CACHE_SECONDS
            finally:
                self._lock.release()
        return dict(self._results)
