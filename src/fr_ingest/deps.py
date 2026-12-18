from __future__ import annotations

from functools import lru_cache

import boto3
from confluent_kafka import Producer
from fastapi import Depends

from fr_core.settings import AppSettings, get_settings
from fr_core.visit.aggregate import VisitStore, build_visit_store
from fr_ingest.idempotency import IdempotencyStore, build_idempotency_store


def get_app_settings() -> AppSettings:
    return get_settings()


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
    )


def get_s3_client(settings: AppSettings = Depends(get_app_settings)):
    return get_s3_client_cached(settings.s3_endpoint, settings.s3_access_key, settings.s3_secret_key)


@lru_cache
def get_kafka_producer_cached(brokers: str) -> Producer:
    return Producer({"bootstrap.servers": brokers})


def get_kafka_producer(settings: AppSettings = Depends(get_app_settings)) -> Producer:
    return get_kafka_producer_cached(settings.kafka_brokers)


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
