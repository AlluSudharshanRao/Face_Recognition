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


@pytest.mark.unit
def test_production_images_are_fixed_by_content(repo_root: str) -> None:
    """A tag can be moved to other code; the checksum cannot."""
    root = Path(repo_root)
    compose = (root / "infra/production/docker-compose.yml").read_text(encoding="utf-8")
    images = re.findall(r"^    image: (\S+)", compose, flags=re.M)
    images += re.findall(r"^FROM (\S+)", (root / "Dockerfile").read_text(encoding="utf-8"), flags=re.M)
    assert len(images) == 11
    assert [i for i in images if not re.search(r"@sha256:[0-9a-f]{64}$", i)] == []


@pytest.mark.unit
def test_nothing_private_gets_into_the_image(repo_root: str) -> None:
    lines = (Path(repo_root) / ".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = [line for line in lines if line and not line.startswith("#")]
    assert rules[0] == "*"  # everything is left out, unless it is named
    assert not [rule for rule in rules if rule.startswith("!") and (".env" in rule or rule in {"!infra", "!infra/production"})]
