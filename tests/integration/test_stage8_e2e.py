from __future__ import annotations

import pytest

from fr_core.settings import get_settings
from fr_e2e import run_all_drills, run_happy_path
from tests.conftest import docker_available


@pytest.mark.integration
def test_stage8_happy_path_e2e() -> None:
    if not docker_available():
        pytest.skip("Docker not available")
    get_settings.cache_clear()
    result = run_happy_path()
    assert result.ok, result.message
    assert result.checks.get("one_event")
    assert result.checks.get("one_notification")
    assert result.checks.get("audit_stage7.notify")


@pytest.mark.integration
def test_stage8_failure_drills() -> None:
    if not docker_available():
        pytest.skip("Docker not available")
    get_settings.cache_clear()
    results = run_all_drills()
    failed = [r for r in results if not r.passed]
    assert not failed, "; ".join(f"{r.name}: {r.observed}" for r in failed)
