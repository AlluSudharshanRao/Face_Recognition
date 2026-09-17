"""Embedding providers (deterministic stub + optional InsightFace)."""

from __future__ import annotations

import hashlib
import math
from functools import lru_cache
from typing import Protocol

from fr_core.db.models import DEFAULT_EMBEDDING_DIM
from fr_core.settings import AppSettings


class FaceNotFoundError(Exception):
    """Raised when a real embedder cannot find a usable face in the image."""


class Embedder(Protocol):
    """Produces a fixed-dimension L2-normalized face embedding from image bytes."""

    @property
    def dim(self) -> int:
        ...

    @property
    def model_name(self) -> str:
        ...

    def embed(self, image_bytes: bytes) -> list[float]:
        ...


class DeterministicEmbedder:
    """Hash-derived embedding for tests and local stack without ONNX.

    Same image bytes always yield the same unit vector; different bytes usually
    diverge enough for threshold-based match/reject in integration tests.
    """

    def __init__(self, *, dim: int = DEFAULT_EMBEDDING_DIM, model_name: str = "deterministic-v1") -> None:
        self._dim = dim
        self._model_name = model_name

    @property
    def dim(self) -> int:
        return self._dim

    @property
    def model_name(self) -> str:
        return self._model_name

    def embed(self, image_bytes: bytes) -> list[float]:
        vec: list[float] = []
        digest = hashlib.sha256(image_bytes).digest()
        while len(vec) < self._dim:
            for i in range(0, len(digest), 4):
                if len(vec) >= self._dim:
                    break
                chunk = digest[i : i + 4]
                if len(chunk) < 4:
                    break
                u = int.from_bytes(chunk, "big", signed=False)
                vec.append((u / (2**32 - 1)) * 2.0 - 1.0)
            digest = hashlib.sha256(digest).digest()
        return _l2_normalize(vec)


def _l2_normalize(vec: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vec))
    if norm <= 0:
        return vec
    return [x / norm for x in vec]


def get_embedder(settings: AppSettings) -> Embedder:
    """Return the configured embedder (cached for heavy backends)."""
    backend = settings.embedding_backend.strip().lower()
    if backend == "deterministic":
        return DeterministicEmbedder(
            dim=settings.embedding_dim,
            model_name=settings.embedding_model_name,
        )
    if backend == "insightface":
        model_name = settings.embedding_model_name
        if model_name == "deterministic-v1":
            model_name = f"insightface-{settings.embedding_insightface_model}"
        return _insightface_embedder(
            model_pack=settings.embedding_insightface_model,
            model_name=model_name,
            det_size=settings.embedding_det_size,
            embedding_dim=settings.embedding_dim,
        )
    raise ValueError(
        f"Unknown EMBEDDING_BACKEND={settings.embedding_backend!r}; "
        "expected 'deterministic' or 'insightface'"
    )


@lru_cache(maxsize=4)
def _insightface_embedder(
    *,
    model_pack: str,
    model_name: str,
    det_size: int,
    embedding_dim: int,
):
    from fr_core.embeddings.insightface_embedder import (
        INSIGHTFACE_EMBEDDING_DIM,
        InsightFaceEmbedder,
    )

    if embedding_dim != INSIGHTFACE_EMBEDDING_DIM:
        raise ValueError(
            f"InsightFace requires EMBEDDING_DIM={INSIGHTFACE_EMBEDDING_DIM} "
            f"(got {embedding_dim}); update .env and re-enroll identities"
        )
    return InsightFaceEmbedder(
        model_pack=model_pack,
        model_name=model_name,
        det_size=det_size,
    )


def clear_embedder_cache() -> None:
    """Test helper: drop cached InsightFace instances."""
    _insightface_embedder.cache_clear()
