from __future__ import annotations

import math

import pytest

from fr_core.embeddings.embedder import DeterministicEmbedder


@pytest.mark.unit
def test_deterministic_embedder_is_stable() -> None:
    embedder = DeterministicEmbedder(dim=128)
    a = embedder.embed(b"\xff\xd8" + b"\x01" * 64 + b"\xff\xd9")
    b = embedder.embed(b"\xff\xd8" + b"\x01" * 64 + b"\xff\xd9")
    assert a == b


@pytest.mark.unit
def test_deterministic_embedder_is_unit_normalized() -> None:
    embedder = DeterministicEmbedder(dim=128)
    vec = embedder.embed(b"face-bytes")
    norm = math.sqrt(sum(x * x for x in vec))
    assert norm == pytest.approx(1.0, rel=1e-5)


@pytest.mark.unit
def test_different_images_are_below_default_match_threshold() -> None:
    embedder = DeterministicEmbedder(dim=128)
    a = embedder.embed(b"enroll-reference")
    b = embedder.embed(b"unknown-stranger")
    similarity = sum(x * y for x, y in zip(a, b, strict=True))
    assert similarity < 0.92
