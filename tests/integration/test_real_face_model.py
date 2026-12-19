"""The quality limits and matching with real pictures. Needs the [ml] extra and its model."""

from __future__ import annotations

from pathlib import Path

import pytest

from fr_core.embeddings.embedder import FaceNotFoundError, clear_embedder_cache, get_embedder
from fr_core.embeddings.quality import PhotoNotUsableError, embed_reference_photo, is_clear
from fr_core.embeddings.similarity import cosine
from fr_core.settings import AppSettings

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module")
def model():
    pytest.importorskip("insightface")
    if not (Path.home() / ".insightface/models/buffalo_l").is_dir():
        pytest.skip("buffalo_l is not downloaded")
    from fr_core.embeddings.insightface_embedder import InsightFaceEmbedder

    return InsightFaceEmbedder()


@pytest.fixture(scope="module")
def group():
    """A photo of six people that ships with insightface."""
    import cv2
    import insightface

    return cv2.imread(str(Path(insightface.__file__).parent / "data/images/t1.jpg"))


def _jpeg(image) -> bytes:
    import cv2

    return cv2.imencode(".jpg", image, [1, 95])[1].tobytes()


def _portrait(model, group, index: int):
    x1, y1, x2, y2 = (int(v) for v in model.embed_all(_jpeg(group), max_faces=20)[index].bbox)
    pad = (x2 - x1) // 2
    return group[max(0, y1 - pad) : y2 + pad, max(0, x1 - pad) : x2 + pad]


def test_everyone_in_a_group_is_found_and_told_apart(model, group) -> None:
    faces = model.embed_all(_jpeg(group), max_faces=20)
    assert len(faces) == 6
    assert all(is_clear(f) for f in faces)
    pairs = [cosine(a.embedding, b.embedding) for i, a in enumerate(faces) for b in faces[:i]]
    assert max(pairs) < 0.40


def test_more_faces_than_allowed_is_logged(model, group, caplog: pytest.LogCaptureFixture) -> None:
    assert len(model.embed_all(_jpeg(group), max_faces=2)) == 2
    assert "6 faces in one image" in caplog.text


def test_blurred_and_smeared_faces_are_unclear(model, group) -> None:
    import cv2
    import numpy as np

    smear = np.zeros((31, 31), np.float32)
    smear[15] = 1 / 31
    damaged = {
        "blurred": cv2.GaussianBlur(group, (0, 0), 8),
        "smeared sideways": cv2.filter2D(group, -1, smear),
        "smeared upwards": cv2.filter2D(group, -1, smear.T),
    }
    for how, image in damaged.items():
        faces = model.embed_all(_jpeg(image), max_faces=20)
        assert faces and not any(is_clear(f) for f in faces), how


def test_usable_pictures_stay_clear(model, group) -> None:
    import cv2
    import numpy as np

    half = cv2.resize(group, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    for image in (half, cv2.GaussianBlur(group, (0, 0), 1), (group * 0.12).astype(np.uint8)):
        faces = model.embed_all(_jpeg(image), max_faces=20)
        assert len(faces) == 6 and all(is_clear(f) for f in faces)


def test_reference_photos(model, group) -> None:
    import cv2
    import numpy as np

    with pytest.raises(PhotoNotUsableError, match="more than one"):
        embed_reference_photo(model, _jpeg(group))
    portrait = _portrait(model, group, 0)
    assert len(embed_reference_photo(model, _jpeg(portrait))) == 512
    with pytest.raises(PhotoNotUsableError, match="blurry"):
        embed_reference_photo(model, _jpeg(cv2.GaussianBlur(portrait, (0, 0), 6)))
    small = np.zeros((400, 400, 3), np.uint8)
    tiny = cv2.resize(portrait, (90, 90), interpolation=cv2.INTER_AREA)
    small[:90, :90] = tiny
    with pytest.raises(PhotoNotUsableError, match="too small"):
        embed_reference_photo(model, _jpeg(small))
    with pytest.raises(FaceNotFoundError):
        embed_reference_photo(model, _jpeg(np.zeros((300, 300, 3), np.uint8)))


def test_configured_embedder(model, group) -> None:
    settings = AppSettings().model_copy(
        update={"embedding_backend": "insightface", "embedding_model_name": "deterministic-v1"},
    )
    clear_embedder_cache()
    embedder = get_embedder(settings)
    assert (embedder.model_name, embedder.dim) == ("insightface-buffalo_l", 512)
    portrait = _jpeg(_portrait(model, group, 0))
    assert cosine(embedder.embed(portrait), model.embed_all(_jpeg(group))[0].embedding) > 0.8
    with pytest.raises(FaceNotFoundError, match="decode"):
        embedder.embed(b"not an image")
    with pytest.raises(ValueError, match="EMBEDDING_DIM=512"):
        get_embedder(settings.model_copy(update={"embedding_dim": 128}))


def test_sharp_faces_count_even_if_the_detector_is_less_sure(model, group) -> None:
    import cv2

    unsure = 0
    for index in range(6):
        x1, y1, x2, y2 = model.embed_all(_jpeg(group), max_faces=20)[index].bbox
        pad = 0.35 * (x2 - x1)
        tight = group[int(max(0, y1 - pad)) : int(y2 + pad), int(max(0, x1 - pad)) : int(x2 + pad)]
        (face,) = model.embed_all(_jpeg(cv2.resize(cv2.flip(tight, 1), None, fx=1.4, fy=1.4)))
        unsure += face.quality < 0.7
        assert is_clear(face), (index, face.quality)
    assert unsure  # otherwise this test shows nothing
