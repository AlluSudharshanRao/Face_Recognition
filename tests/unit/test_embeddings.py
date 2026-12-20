from __future__ import annotations

import math

import pytest

from fr_core.embeddings.embedder import DeterministicEmbedder, FaceNotFoundError, get_embedder
from fr_core.settings import AppSettings


def _base_settings(**overrides: object) -> AppSettings:
    data = {
        "DATABASE_URL": "postgresql+psycopg://app:app@localhost:5432/app",
        "REDIS_URL": "redis://localhost:6379/0",
        "KAFKA_BROKERS": "localhost:19092",
        "S3_ENDPOINT": "http://localhost:9000",
        "S3_ACCESS_KEY": "minioadmin",
        "S3_SECRET_KEY": "minioadmin",
        "S3_BUCKET_RAW": "frames-raw",
        "S3_BUCKET_CROPS": "frames-crops",
        "S3_BUCKET_EVENTS": "frames-events",
        "S3_BUCKET_MODELS": "models",
        "AUTH_MODE": "disabled",
        "EMBEDDING_BACKEND": "deterministic",
        "EMBEDDING_DIM": 512,
        "EMBEDDING_MODEL_NAME": "deterministic-v1",
    }
    data.update(overrides)
    return AppSettings(**data)


@pytest.mark.unit
def test_deterministic_embedder_is_stable() -> None:
    embedder = DeterministicEmbedder(dim=512)
    a = embedder.embed(b"\xff\xd8" + b"\x01" * 64 + b"\xff\xd9")
    b = embedder.embed(b"\xff\xd8" + b"\x01" * 64 + b"\xff\xd9")
    assert a == b
    assert len(a) == 512


@pytest.mark.unit
def test_deterministic_embedder_is_unit_normalized() -> None:
    embedder = DeterministicEmbedder(dim=512)
    vec = embedder.embed(b"face-bytes")
    norm = math.sqrt(sum(x * x for x in vec))
    assert norm == pytest.approx(1.0, rel=1e-5)


@pytest.mark.unit
def test_different_images_are_below_default_match_threshold() -> None:
    embedder = DeterministicEmbedder(dim=512)
    a = embedder.embed(b"enroll-reference")
    b = embedder.embed(b"unknown-stranger")
    similarity = sum(x * y for x, y in zip(a, b, strict=True))
    assert similarity < 0.92


@pytest.mark.unit
def test_get_embedder_deterministic() -> None:
    embedder = get_embedder(_base_settings())
    assert embedder.model_name == "deterministic-v1"
    assert len(embedder.embed(b"abc")) == 512


@pytest.mark.unit
def test_get_embedder_rejects_unknown_backend() -> None:
    with pytest.raises(ValueError, match="EMBEDDING_BACKEND"):
        _base_settings(EMBEDDING_BACKEND="magic")
    with pytest.raises(ValueError, match="Unknown EMBEDDING_BACKEND"):
        get_embedder(_base_settings().model_copy(update={"embedding_backend": "magic"}))


@pytest.mark.unit
def test_face_not_found_is_exception() -> None:
    assert issubclass(FaceNotFoundError, Exception)


@pytest.mark.unit
def test_deterministic_embed_all_single_face() -> None:
    embedder = DeterministicEmbedder(dim=512)
    faces = embedder.embed_all(b"face-bytes", max_faces=5)
    assert len(faces) == 1
    assert faces[0].quality == 1.0
    assert faces[0].bbox == [0.0, 0.0, 1.0, 1.0]
    assert faces[0].embedding == embedder.embed(b"face-bytes")


@pytest.mark.unit
def test_deterministic_embed_all_respects_max_faces_zero() -> None:
    embedder = DeterministicEmbedder(dim=512)
    assert embedder.embed_all(b"face-bytes", max_faces=0) == []
