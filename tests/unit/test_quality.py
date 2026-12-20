from __future__ import annotations

from types import SimpleNamespace

import pytest

from fr_core.embeddings.embedder import DeterministicEmbedder, FaceEmbedding
from fr_core.embeddings.quality import PhotoNotUsableError, embed_reference_photo, is_clear
from fr_core.embeddings.similarity import best_cosine, cosine


def _face(size: float = 200, quality: float = 0.9, sharpness: float | None = 30.0, yaw: float | None = 0, pitch: float | None = 0):
    return FaceEmbedding(
        bbox=[10, 10, 10 + size, 30 + size], embedding=[size], quality=quality, sharpness=sharpness, yaw=yaw, pitch=pitch,
    )


def _embed(*faces: FaceEmbedding) -> list[float]:
    return embed_reference_photo(SimpleNamespace(embed_all=lambda _b, max_faces: list(faces)), b"")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("face", "clear"),
    [
        (_face(), True),
        (_face(size=19), False),
        (_face(quality=0.5), False),
        (_face(sharpness=2.0), False),
        (_face(size=1, sharpness=None), True),  # the test embedder measures nothing
    ],
)
def test_is_clear(face: FaceEmbedding, clear: bool) -> None:
    assert is_clear(face) is clear


@pytest.mark.unit
@pytest.mark.parametrize(
    ("faces", "reason"),
    [
        ([_face(size=50)], "too small"),
        ([_face(sharpness=6.0)], "blurry"),
        ([_face(quality=0.6)], "blurry"),
        ([_face(yaw=-55)], "turned away"),
        ([_face(pitch=50)], "turned away"),
        ([_face(size=100), _face(size=200)], "more than one face"),
    ],
)
def test_poor_reference_photos_are_refused(faces: list[FaceEmbedding], reason: str) -> None:
    with pytest.raises(PhotoNotUsableError, match=reason):
        _embed(*faces)


@pytest.mark.unit
def test_good_reference_photos_are_accepted() -> None:
    assert _embed(_face()) == [200]
    assert _embed(_face(size=40), _face(size=200)) == [200]  # somebody small in the background
    assert _embed(_face(yaw=None, pitch=None)) == [200]
    assert len(embed_reference_photo(DeterministicEmbedder(), b"x")) == 512


@pytest.mark.unit
def test_cosine() -> None:
    assert cosine([1, 0], [2, 0]) == pytest.approx(1)
    assert cosine([1, 0], [0, 1]) == cosine([0, 0], [1, 0]) == cosine([1], [1, 0]) == cosine(None, [1]) == 0
    assert best_cosine([1, 0], [[0, 1], [1, 1]]) == pytest.approx(0.7071, abs=1e-3)
    assert best_cosine([1, 0], []) == 0
