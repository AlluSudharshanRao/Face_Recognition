"""Cheap JPEG validation for ingestion (SOI/EOI markers, size cap)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO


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

    return ValidatedJpeg(data=data, size_bytes=len(data))


def validate_jpeg_bytes(data: bytes, *, max_bytes: int) -> ValidatedJpeg:
    """Validate in-memory JPEG bytes (e.g. frames sampled from video)."""
    from io import BytesIO

    return read_and_validate_jpeg(BytesIO(data), max_bytes=max_bytes)
