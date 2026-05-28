from __future__ import annotations

import os
import sys

import pytest

from tests.conftest import run_cmd


@pytest.mark.integration
def test_alembic_current_is_head(repo_root: str) -> None:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL not set (copy .env.example to .env and/or export DATABASE_URL)")

    res = run_cmd([sys.executable, "-m", "alembic", "current"], cwd=repo_root, timeout_s=60)
    assert res.returncode == 0, res.stderr
    assert "(head)" in res.stdout

