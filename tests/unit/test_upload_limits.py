from __future__ import annotations

import struct

import pytest

from fr_ingest.jpeg import JpegValidationError, validate_jpeg_bytes
from test_ingest_endpoint import _client_with_overrides, _FakeProducer, _FakeS3

TINY_JPEG = b"\xff\xd8\xff\xd9"


def _jpeg(width: int, height: int, *, before: bytes = b"") -> bytes:
    sof = b"\xff\xc0" + struct.pack(">HBHHB", 11, 8, height, width, 1) + b"\x01\x11\x00"
    return b"\xff\xd8" + before + sof + b"\xff\xd9"


@pytest.mark.unit
def test_phone_photo_size_is_accepted() -> None:
    assert validate_jpeg_bytes(_jpeg(8064, 6048), max_bytes=1000)


@pytest.mark.unit
@pytest.mark.parametrize(
    "before",
    [
        b"",
        b"\xff\xe1\x00\x08" + b"\xff\xc0\x00\x00\x01\x01",  # a size inside metadata must not count
        b"stray bytes",
        b"\xff\xff\xff",
    ],
)
def test_image_declaring_a_huge_size_is_rejected(before: bytes) -> None:
    with pytest.raises(JpegValidationError, match="65000x65000"):
        validate_jpeg_bytes(_jpeg(65000, 65000, before=before), max_bytes=1000)


@pytest.mark.unit
@pytest.mark.parametrize("route", ["/ingest/frame", "/ingest/video"])
@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("device_id", "x" * 101),
        ("camera_name", "x" * 101),
        ("location", "x" * 201),
        ("visit_id", "x" * 101),
        ("visit_id", "a\x00b"),
    ],
)
def test_values_postgres_cannot_store_are_rejected(route: str, field: str, value: str) -> None:
    producer = _FakeProducer()
    client = _client_with_overrides(fake_s3=_FakeS3(), fake_kafka=producer)
    name = route.rsplit("/", 1)[-1]
    response = client.post(
        route,
        data={"device_id": "d", "camera_name": "c", "timestamp_ms": 1, field: value},
        files={name: ("x", TINY_JPEG, "application/octet-stream")},
    )
    assert response.status_code == 422, response.text
    assert producer.records == []


@pytest.mark.unit
def test_undecodable_image_counts_as_no_face() -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    from fr_core.embeddings.embedder import FaceNotFoundError
    from fr_core.embeddings.insightface_embedder import InsightFaceEmbedder

    embedder = object.__new__(InsightFaceEmbedder)  # skip loading the model
    embedder._cv2, embedder._np = cv2, np
    real = cv2.imencode(".jpg", np.zeros((16, 16, 3), np.uint8))[1].tobytes()
    start = real.index(b"\xff\xc0") + 5
    huge = real[:start] + struct.pack(">HH", 65000, 65000) + real[start + 4 :]
    with pytest.raises(FaceNotFoundError, match="could not decode"):
        embedder.embed_all(huge)
