from __future__ import annotations

import re

import pytest

from tests.conftest import docker_available, run_cmd


def _compose(repo_root: str, *args: str, timeout_s: int = 60):
    return run_cmd(["docker", "compose", "-f", "infra/docker-compose.yml", *args], cwd=repo_root, timeout_s=timeout_s)


@pytest.mark.integration
def test_stage1_gate(repo_root: str) -> None:
    if not docker_available():
        pytest.skip("docker not available on PATH")

    # Require that the stack is already up; we don't auto-start/stop in tests to avoid destructive behavior.
    ps = _compose(repo_root, "ps", timeout_s=30)
    if ps.returncode != 0:
        pytest.skip(f"docker compose not usable:\n{ps.stderr}")
    if "postgres" not in ps.stdout or "redpanda" not in ps.stdout:
        pytest.skip("local stack not running; start it with: docker compose -f infra/docker-compose.yml up -d")

    # Postgres: pgvector extension exists.
    pg = _compose(
        repo_root,
        "exec",
        "-T",
        "postgres",
        "psql",
        "-U",
        "app",
        "-d",
        "app",
        "-tAc",
        "SELECT EXISTS(SELECT 1 FROM pg_extension WHERE extname = 'vector');",
        timeout_s=30,
    )
    assert pg.returncode == 0
    assert pg.stdout.strip() == "t"

    # Redis: ping
    r = _compose(repo_root, "exec", "-T", "redis", "redis-cli", "ping", timeout_s=30)
    assert r.returncode == 0
    assert r.stdout.strip() == "PONG"

    # MinIO: put/get using mc inside the init image.
    mc_script = "\n".join(
        [
            "set -e",
            "mc alias set local http://minio:9000 minioadmin minioadmin",
            "echo stage1-verify | mc pipe local/frames-raw/stage1-verify.txt",
            "line=$(mc cat local/frames-raw/stage1-verify.txt)",
            '[ "$line" = "stage1-verify" ]',
        ]
    )
    mc = _compose(
        repo_root,
        "run",
        "--rm",
        "--no-deps",
        "--entrypoint",
        "/bin/sh",
        "minio-init",
        "-c",
        mc_script,
        timeout_s=60,
    )
    assert mc.returncode == 0, mc.stderr

    # Kafka: produce + consume the same partition.
    payload = "stage1-kafka-pytest"
    prod = _compose(
        repo_root,
        "exec",
        "-T",
        "redpanda",
        "/bin/sh",
        "-lc",
        f"printf '%s\\n' '{payload}' | rpk topic produce frames.incoming --brokers 127.0.0.1:9092",
        timeout_s=30,
    )
    assert prod.returncode == 0
    m = re.search(r"partition\s+(?P<p>\d+)", prod.stdout)
    assert m, f"Could not parse produced partition. Output:\n{prod.stdout}"
    p = m.group("p")

    cons = _compose(
        repo_root,
        "exec",
        "-T",
        "redpanda",
        "/bin/sh",
        "-lc",
        f"rpk topic consume frames.incoming --brokers 127.0.0.1:9092 -p {p} -n 1 -o -1 -f '%v\\n'",
        timeout_s=30,
    )
    assert cons.returncode == 0
    assert payload in cons.stdout

