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


@pytest.fixture(scope="session")
def repo_root() -> str:
    # tests/ is at repo_root/tests; walk up one directory
    return os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def docker_available() -> bool:
    return shutil.which("docker") is not None

