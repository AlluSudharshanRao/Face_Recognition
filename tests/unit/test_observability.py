"""Observability helpers (metrics / MLflow) behave when disabled."""

from __future__ import annotations

import pytest

from fr_core.observability.metrics import metrics_enabled, observe_http_request
from fr_core.observability.mlflow_tracking import mlflow_enabled
from fr_core.settings import AppSettings

pytestmark = pytest.mark.unit


def test_metrics_disabled_is_noop(monkeypatch) -> None:
    monkeypatch.setenv("METRICS_ENABLED", "false")
    settings = AppSettings()
    assert not metrics_enabled(settings)
    observe_http_request(
        method="GET",
        path="/healthz",
        status_code=200,
        duration_seconds=0.01,
        settings=settings,
    )


def test_mlflow_disabled_by_default(monkeypatch) -> None:
    monkeypatch.setenv("MLFLOW_ENABLED", "false")
    settings = AppSettings()
    assert not mlflow_enabled(settings)
