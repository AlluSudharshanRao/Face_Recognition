from __future__ import annotations

import sys

import pytest

from tests.conftest import run_cmd


@pytest.mark.integration
def test_alembic_current_is_head(repo_root: str) -> None:
    res = run_cmd([sys.executable, "-m", "alembic", "current"], cwd=repo_root, timeout_s=60)
    assert res.returncode == 0, res.stderr
    assert "(head)" in res.stdout

