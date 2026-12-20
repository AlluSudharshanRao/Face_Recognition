"""Prometheus metrics for ingestion and worker services."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.metrics")

# Device ids come from the outside; each one adds a metric that is kept until the worker stops.
MAX_DEVICE_LABELS = 100
_device_labels: set[str] = set()


def _device_label(device_id: str) -> str:
    if device_id not in _device_labels:
        if len(_device_labels) >= MAX_DEVICE_LABELS:
            return "other"
        _device_labels.add(device_id)
    return device_id

# Lazy singletons so imports work without prometheus-client installed.
_COUNTERS: dict | None = None
_HISTOGRAM: object | None = None
_WORKER_COUNTERS: dict | None = None
_HEALTH: Any = None


def _ingest_metrics():
    global _COUNTERS, _HISTOGRAM
    if _COUNTERS is not None:
        return _COUNTERS, _HISTOGRAM
    from prometheus_client import Counter, Histogram

    _COUNTERS = Counter(
        "fr_ingest_http_requests_total",
        "HTTP requests to fr_ingest",
        ["method", "path", "status"],
    )
    _HISTOGRAM = Histogram(
        "fr_ingest_http_request_duration_seconds",
        "HTTP request latency for fr_ingest",
        ["method", "path"],
        buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0),
    )
    return _COUNTERS, _HISTOGRAM


def _worker_metrics():
    global _WORKER_COUNTERS
    if _WORKER_COUNTERS is not None:
        return _WORKER_COUNTERS
    from prometheus_client import Counter, Gauge

    _WORKER_COUNTERS = {
        "processed": Counter(
            "fr_worker_messages_processed_total",
            "Kafka messages processed successfully",
            ["device_id"],
        ),
        "skipped": Counter(
            "fr_worker_messages_skipped_total",
            "Kafka messages skipped (malformed or filtered)",
        ),
        "events": Counter(
            "fr_worker_events_committed_total",
            "Events committed after temporal voting",
            ["result"],
        ),
        "errors": Counter(
            "fr_worker_processing_errors_total",
            "Processing failures in fr_worker",
        ),
        "set_aside": Counter(
            "fr_worker_photos_set_aside_total",
            "Photos that can never be processed, copied to the failed topic",
        ),
        "alive": Gauge(
            "fr_worker_alive_timestamp_seconds",
            "When the worker last showed that it is working",
        ),
        "waiting": Gauge(
            "fr_worker_photos_waiting",
            "Photos in the queue that this worker still has to look at",
        ),
    }
    return _WORKER_COUNTERS


def metrics_enabled(settings: AppSettings) -> bool:
    return settings.metrics_enabled


def observe_http_request(
    *,
    method: str,
    path: str,
    status_code: int,
    duration_seconds: float,
    settings: AppSettings,
) -> None:
    if not metrics_enabled(settings):
        return
    try:
        counter, histogram = _ingest_metrics()
        counter.labels(method=method, path=path, status=str(status_code)).inc()
        histogram.labels(method=method, path=path).observe(duration_seconds)
    except Exception:
        logger.debug("failed to record ingest metrics", exc_info=True)


def record_worker_processed(device_id: str, settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["processed"].labels(device_id=_device_label(device_id)).inc()
    except Exception:
        logger.debug("failed to record worker processed metric", exc_info=True)


def record_worker_skipped(settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["skipped"].inc()
    except Exception:
        logger.debug("failed to record worker skipped metric", exc_info=True)


def record_worker_event_committed(vote_result: str, settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["events"].labels(result=vote_result).inc()
    except Exception:
        logger.debug("failed to record worker event metric", exc_info=True)


def record_worker_error(settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["errors"].inc()
    except Exception:
        logger.debug("failed to record worker error metric", exc_info=True)


def record_worker_set_aside(settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["set_aside"].inc()
    except Exception:
        logger.debug("failed to record a photo set aside", exc_info=True)


def record_worker_alive(settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["alive"].set_to_current_time()
    except Exception:
        logger.debug("failed to record that the worker is alive", exc_info=True)


def record_photos_waiting(count: int, settings: AppSettings) -> None:
    if not metrics_enabled(settings):
        return
    try:
        _worker_metrics()["waiting"].set(count)
    except Exception:
        logger.debug("failed to record waiting photos", exc_info=True)


def record_health(results: dict[str, str]) -> None:
    """What the last health check found: 1 for every part that works, 0 for one that does not."""
    try:
        global _HEALTH
        if _HEALTH is None:
            from prometheus_client import Gauge

            _HEALTH = Gauge("fr_part_works", "Whether this part of the system works", ["part"])
        for part, result in results.items():
            _HEALTH.labels(part=part).set(result == "ok")
    except Exception:
        logger.debug("failed to record health", exc_info=True)


def record_certificate_expiry(timestamp: float) -> None:
    try:
        from prometheus_client import Gauge

        Gauge("fr_certificate_expires_timestamp_seconds", "When the HTTPS certificate expires").set(timestamp)
    except Exception:
        logger.debug("failed to record the certificate", exc_info=True)


def start_worker_metrics_server(settings: AppSettings) -> None:
    """Expose /metrics on WORKER_METRICS_PORT (default 9101)."""
    if not metrics_enabled(settings):
        return
    try:
        from prometheus_client import start_http_server

        start_http_server(settings.worker_metrics_port)
        logger.info("worker metrics listening on port %s", settings.worker_metrics_port)
    except Exception:
        logger.warning("failed to start worker metrics server", exc_info=True)


def render_prometheus_metrics() -> tuple[bytes, str]:
    from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

    return generate_latest(), CONTENT_TYPE_LATEST
