from __future__ import annotations

import logging
from functools import lru_cache

import boto3
from botocore.config import Config
from confluent_kafka import Producer
from fastapi import Depends
from starlette.requests import Request

from fr_core import live_settings
from fr_core.queue import queue_connection
from fr_core.settings import AppSettings, get_settings
from fr_core.visit.aggregate import VisitStore, build_visit_store
from fr_ingest.idempotency import IdempotencyStore, build_idempotency_store


logger = logging.getLogger("fr_ingest.deps")

# An outage has to end in an error the device can act on, not in a request that hangs.
KAFKA_DELIVERY_TIMEOUT_S = 10
_S3_CONFIG = Config(
    connect_timeout=3, read_timeout=15, retries={"total_max_attempts": 2}, max_pool_connections=32,
)


def get_app_settings() -> AppSettings:
    """The environment's settings, with those changed on the dashboard."""
    from fr_worker.db import session_scope  # noqa: PLC0415 - the database is only needed here

    return live_settings.effective(get_settings(), session_scope)


def settings_for_request(request: Request) -> AppSettings | None:
    """Settings for middleware: prefers FastAPI dependency overrides (unit tests)."""
    override = request.app.dependency_overrides.get(get_app_settings)
    if override is not None:
        return override()
    try:
        return get_settings()
    except Exception:
        logger.debug("settings unavailable", exc_info=True)
        return None


@lru_cache
def get_s3_client_cached(
    endpoint: str,
    access_key: str,
    secret_key: str,
):
    return boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access_key,
        aws_secret_access_key=secret_key,
        region_name="us-east-1",
        config=_S3_CONFIG,
    )


def get_s3_client(settings: AppSettings = Depends(get_app_settings)):
    return get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)


@lru_cache
def get_kafka_producer_cached(connection: frozenset[tuple[str, str]]) -> Producer:
    # Give up on a message when its request does; otherwise it is delivered after the device was
    # told it failed and sent it again.
    return Producer({**dict(connection), "message.timeout.ms": KAFKA_DELIVERY_TIMEOUT_S * 1000 - 500})


def get_kafka_producer(settings: AppSettings = Depends(get_app_settings)) -> Producer:
    return get_kafka_producer_cached(frozenset(queue_connection(settings).items()))


_store: IdempotencyStore | None = None


def get_idempotency_store(settings: AppSettings = Depends(get_app_settings)) -> IdempotencyStore:
    global _store
    if _store is None:
        _store = build_idempotency_store(settings)
    return _store


_visit_store: VisitStore | None = None


def get_visit_store(settings: AppSettings = Depends(get_app_settings)) -> VisitStore:
    global _visit_store
    if _visit_store is None:
        _visit_store = build_visit_store(settings)
    return _visit_store


def reset_cached_clients_for_tests() -> None:
    """Clear process-wide caches (unit tests only)."""
    global _store, _visit_store
    _store = None
    _visit_store = None
    get_s3_client_cached.cache_clear()
    get_kafka_producer_cached.cache_clear()
    get_settings.cache_clear()
