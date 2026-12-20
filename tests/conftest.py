from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

import pytest


@dataclass(frozen=True)
class CmdResult:
    stdout: str
    stderr: str
    returncode: int


def run_cmd(
    args: list[str],
    *,
    cwd: str | None = None,
    timeout_s: int = 60,
    env: dict[str, str] | None = None,
) -> CmdResult:
    p = subprocess.run(
        args,
        cwd=cwd,
        text=True,
        capture_output=True,
        timeout=timeout_s,
        env=env,
    )
    return CmdResult(stdout=p.stdout, stderr=p.stderr, returncode=p.returncode)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """CI selects tests by marker, so a test without one would silently never run there."""
    kinds = ("unit", "integration", "production")
    unmarked = [i.nodeid for i in items if not any(i.get_closest_marker(kind) for kind in kinds)]
    if unmarked:
        raise pytest.UsageError("mark these tests as unit, integration or production: " + ", ".join(unmarked))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    return _skip_is_failure((yield))


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector: pytest.Collector):
    return _skip_is_failure((yield))


def _skip_is_failure(report):
    """With FAIL_ON_SKIP=1, as in CI: a package missing there once left the face tests out unnoticed."""
    if report.skipped and not hasattr(report, "wasxfail") and os.environ.get("FAIL_ON_SKIP") == "1":
        reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else report.longrepr
        report.outcome, report.longrepr = "failed", f"{reason} (FAIL_ON_SKIP=1)"
    return report


@pytest.fixture(scope="session")
def repo_root() -> str:
    # tests/ is at repo_root/tests; walk up one directory
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def docker_available() -> bool:
    return shutil.which("docker") is not None

