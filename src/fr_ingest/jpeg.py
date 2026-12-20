"""Cheap JPEG validation for ingestion (SOI/EOI markers, size cap)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO


# A few hundred bytes can declare an image that needs gigabytes to decode.
MAX_JPEG_PIXELS = 100_000_000

# Start-of-frame markers carry the image size (C4, C8 and CC are not frame headers).
_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
_NO_PAYLOAD_MARKERS = frozenset({0x01, *range(0xD0, 0xDA)})


class JpegValidationError(ValueError):
    """Raised when uploaded bytes are not a valid JPEG within limits."""


@dataclass(frozen=True)
class ValidatedJpeg:
    data: bytes
    size_bytes: int


def read_and_validate_jpeg(stream: BinaryIO, *, max_bytes: int) -> ValidatedJpeg:
    """Read up to max_bytes from stream and validate minimal JPEG structure."""
    chunks: list[bytes] = []
    total = 0
    chunk_size = 64 * 1024

    while True:
        part = stream.read(chunk_size)
        if not part:
            break
        total += len(part)
        if total > max_bytes:
            raise JpegValidationError(f"upload exceeds maximum size of {max_bytes} bytes")
        chunks.append(part)

    data = b"".join(chunks)
    if len(data) < 4:
        raise JpegValidationError("upload too small to be a JPEG")

    if data[:2] != b"\xff\xd8":
        raise JpegValidationError("missing JPEG SOI marker (expected FF D8)")

    if data[-2:] != b"\xff\xd9":
        raise JpegValidationError("missing JPEG EOI marker (expected FF D9 at end)")

    size = _declared_size(data)
    if size is not None and size[0] * size[1] > MAX_JPEG_PIXELS:
        raise JpegValidationError(
            f"image is {size[0]}x{size[1]}; the maximum is {MAX_JPEG_PIXELS} pixels"
        )

    return ValidatedJpeg(data=data, size_bytes=len(data))


def _declared_size(data: bytes) -> tuple[int, int] | None:
    """Return (width, height) from the JPEG header without decoding, or None if absent."""
    pos = 2
    while True:
        # Like decoders do, skip stray bytes and 0xFF padding before the next marker.
        pos = data.find(b"\xff", pos)
        if pos < 0 or pos + 1 >= len(data):
            return None
        marker = data[pos + 1]
        if marker in (0x00, 0xFF):
            pos += 1
            continue
        pos += 2
        if marker in _NO_PAYLOAD_MARKERS:
            continue
        if marker in _SOF_MARKERS:
            if pos + 7 > len(data):
                return None
            height = int.from_bytes(data[pos + 3 : pos + 5], "big")
            width = int.from_bytes(data[pos + 5 : pos + 7], "big")
            return width, height
        if marker == 0xDA or pos + 2 > len(data):  # image data starts; no size was declared
            return None
        pos += max(2, int.from_bytes(data[pos : pos + 2], "big"))


def validate_jpeg_bytes(data: bytes, *, max_bytes: int) -> ValidatedJpeg:
    """Validate in-memory JPEG bytes (e.g. frames sampled from video)."""
    from io import BytesIO

    return read_and_validate_jpeg(BytesIO(data), max_bytes=max_bytes)
