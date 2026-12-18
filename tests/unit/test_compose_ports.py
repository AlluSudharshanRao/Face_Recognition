from __future__ import annotations

import re
from pathlib import Path

import pytest


@pytest.mark.unit
def test_compose_publishes_ports_on_localhost_only(repo_root: str) -> None:
    text = (Path(repo_root) / "infra" / "docker-compose.yml").read_text(encoding="utf-8")
    blocks = re.findall(r"^    ports:\n((?:^      .*\n)+)", text, flags=re.M)
    ports = re.findall(r'- "?([^"\n]+)"?', "".join(blocks))
    assert len(ports) >= 12
    assert [p for p in ports if not p.startswith("127.0.0.1:")] == []
