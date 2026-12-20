"""Dependency failure drills (unreachable endpoints)."""

from __future__ import annotations

import io
from typing import Any

import boto3
from confluent_kafka import Producer
from fastapi.testclient import TestClient

from fr_core.queue import queue_connection
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings, get_settings
from fr_e2e.jpeg import minimal_jpeg
from fr_e2e.types import DrillResult
from fr_ingest.app import create_app as create_ingest_app
from fr_ingest.deps import (
    get_app_settings,
    get_kafka_producer,
    get_s3_client,
    reset_cached_clients_for_tests,
)
from fr_worker import db as worker_db
from fr_worker.deps import get_s3_client as worker_get_s3_client
from fr_worker.errors import describe_error, is_retryable
from fr_worker.worker import STAGE_VOTING, process_incoming

# Ports that should refuse connections quickly on localhost.
_BAD_HOST = "127.0.0.1"
_BAD_PORT = "59999"


def _clone_settings(settings: AppSettings, **overrides: Any) -> AppSettings:
    # AppSettings derives from BaseSettings and uses validation_alias for env keys.
    # model_validate(model_dump(...)) can unexpectedly re-read from environment.
    # model_copy keeps the in-memory settings object and applies updates reliably.
    return settings.model_copy(update=overrides)


def _s3_client_for(settings: AppSettings):
    return boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
    )


def _kafka_producer_for(settings: AppSettings) -> Producer:
    return Producer(queue_connection(settings))


def _bind_ingest_deps(app, cfg: AppSettings) -> None:
    app.dependency_overrides[get_app_settings] = lambda: cfg
    app.dependency_overrides[get_s3_client] = lambda: _s3_client_for(cfg)
    app.dependency_overrides[get_kafka_producer] = lambda: _kafka_producer_for(cfg)


def _ingest_client(cfg: AppSettings) -> TestClient:
    reset_cached_clients_for_tests()
    app = create_ingest_app()
    _bind_ingest_deps(app, cfg)
    return TestClient(app)


def _upload_frame(settings: AppSettings, *, device_id: str, seed: int) -> FrameIncomingMessage:
    client = _ingest_client(settings)
    jpeg = minimal_jpeg(seed)
    resp = client.post(
        "/ingest/frame",
        data={
            "device_id": device_id,
            "camera_name": "front",
            "timestamp_ms": 1_710_000_000_000 + seed,
        },
        files={"frame": ("x.jpg", io.BytesIO(jpeg), "image/jpeg")},
    )
    reset_cached_clients_for_tests()
    if resp.status_code != 202:
        raise RuntimeError(f"drill setup upload failed: {resp.status_code} {resp.text}")
    body = resp.json()
    return FrameIncomingMessage(
        request_id=body["request_id"],
        device_id=device_id,
        camera_name="front",
        timestamp_ms=1_710_000_000_000 + seed,
        s3_key=body["s3_key"],
    )


def drill_ingest_s3_unreachable(settings: AppSettings) -> DrillResult:
    bad = _clone_settings(settings, s3_endpoint=f"http://{_BAD_HOST}:{_BAD_PORT}")
    client = _ingest_client(bad)
    resp = client.post(
        "/ingest/frame",
        data={
            "device_id": "e2e-drill-s3",
            "camera_name": "front",
            "timestamp_ms": 1_710_000_000_000,
        },
        files={"frame": ("x.jpg", io.BytesIO(minimal_jpeg(99)), "image/jpeg")},
    )
    reset_cached_clients_for_tests()
    detail = resp.json().get("detail", "") if resp.status_code != 202 else ""
    ok = resp.status_code == 502 and "s3" in str(detail).lower()
    return DrillResult(
        name="ingest_s3_unreachable",
        passed=ok,
        expected="HTTP 502 with s3 upload failure",
        observed=f"status={resp.status_code} detail={detail!s:.200}",
    )


def drill_ingest_kafka_unreachable(settings: AppSettings) -> DrillResult:
    bad = _clone_settings(settings, kafka_brokers=f"{_BAD_HOST}:{_BAD_PORT}")
    client = _ingest_client(bad)
    resp = client.post(
        "/ingest/frame",
        data={
            "device_id": "e2e-drill-kafka",
            "camera_name": "front",
            "timestamp_ms": 1_710_000_000_001,
        },
        files={"frame": ("x.jpg", io.BytesIO(minimal_jpeg(98)), "image/jpeg")},
    )
    reset_cached_clients_for_tests()
    detail = resp.json().get("detail", "") if resp.status_code != 202 else ""
    ok = resp.status_code == 502 and "kafka" in str(detail).lower()
    return DrillResult(
        name="ingest_kafka_unreachable",
        passed=ok,
        expected="HTTP 502 with kafka publish failure",
        observed=f"status={resp.status_code} detail={detail!s:.200}",
    )


def _recovery_drill(
    settings: AppSettings, incoming: FrameIncomingMessage, *, name: str, outage: Exception | None,
) -> DrillResult:
    """After the outage: was it one the worker waits out, and does the same frame then go through?"""
    try:
        process_incoming(incoming, settings=settings, s3=worker_get_s3_client(settings))
        with worker_db.session_scope() as session:
            recovered = worker_db.already_succeeded(
                session, request_id=incoming.request_id, stage=STAGE_VOTING,
            )
        after = "frame processed" if recovered else "frame not recorded"
    except Exception as exc:
        recovered, after = False, f"failed again: {describe_error(exc)}"
    during = describe_error(outage) if outage else "no error"
    return DrillResult(
        name=name,
        passed=outage is not None and is_retryable(outage) and recovered,
        expected="an error the worker retries, then the same frame succeeds",
        observed=f"during: {during:.120} | after: {after:.120}",
    )


def drill_worker_postgres_unreachable(settings: AppSettings) -> DrillResult:
    import os

    incoming = _upload_frame(settings, device_id="e2e-drill-pg", seed=2)
    prev = os.environ.get("DATABASE_URL")
    bad_url = f"postgresql+psycopg://app:app@{_BAD_HOST}:{_BAD_PORT}/nodb?connect_timeout=2"
    os.environ["DATABASE_URL"] = bad_url
    worker_db.reset_engine_for_tests()
    get_settings.cache_clear()

    s3 = worker_get_s3_client(settings)
    outage: Exception | None = None
    try:
        process_incoming(incoming, settings=settings, s3=s3)
    except Exception as exc:
        outage = exc
    finally:
        if prev is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev
        worker_db.reset_engine_for_tests()
        get_settings.cache_clear()

    return _recovery_drill(settings, incoming, name="worker_postgres_unreachable", outage=outage)


def drill_worker_redis_unreachable(settings: AppSettings) -> DrillResult:
    bad = _clone_settings(
        settings,
        redis_url=f"redis://{_BAD_HOST}:{_BAD_PORT}/0?socket_connect_timeout=1&socket_timeout=1",
    )
    get_settings.cache_clear()

    incoming = _upload_frame(settings, device_id="e2e-drill-redis", seed=3)
    s3 = worker_get_s3_client(settings)
    outage: Exception | None = None
    try:
        process_incoming(incoming, settings=bad, s3=s3)
    except Exception as exc:
        outage = exc
    finally:
        get_settings.cache_clear()

    return _recovery_drill(settings, incoming, name="worker_redis_unreachable", outage=outage)


def run_all_drills(*, settings: AppSettings | None = None) -> list[DrillResult]:
    settings = settings or AppSettings()
    return [
        drill_ingest_s3_unreachable(settings),
        drill_ingest_kafka_unreachable(settings),
        drill_worker_postgres_unreachable(settings),
        drill_worker_redis_unreachable(settings),
    ]
