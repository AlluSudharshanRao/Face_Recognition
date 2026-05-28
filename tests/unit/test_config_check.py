from __future__ import annotations

import os
import sys
import tempfile

import pytest

from tests.conftest import run_cmd


@pytest.mark.unit
def test_config_check_fails_when_missing_env(repo_root: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Run the check in a subprocess with an empty environment and with pydantic-settings
    # env files disabled, so a developer's local `.env` doesn't make this pass.
    env = dict(os.environ)
    env["PYDANTIC_SETTINGS__ENV_FILE"] = ""

    for k in [
        "DATABASE_URL",
        "REDIS_URL",
        "KAFKA_BROKERS",
        "S3_ENDPOINT",
        "S3_ACCESS_KEY",
        "S3_SECRET_KEY",
        "S3_BUCKET_RAW",
        "S3_BUCKET_CROPS",
        "S3_BUCKET_EVENTS",
        "S3_BUCKET_MODELS",
    ]:
        env.pop(k, None)

    # Run from a temp directory so local repo `.env` is not auto-loaded.
    # Keep module resolution by setting PYTHONPATH to the repo root.
    env["PYTHONPATH"] = repo_root
    with tempfile.TemporaryDirectory() as td:
        res = run_cmd([sys.executable, "-m", "fr_core.config_check"], cwd=td, env=env)
    assert res.returncode != 0
    assert "config_check: FAILED" in (res.stderr + res.stdout)

