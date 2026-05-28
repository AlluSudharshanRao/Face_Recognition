"""Minimal valid JPEG bytes for E2E runs."""


def minimal_jpeg(seed: int) -> bytes:
    return b"\xff\xd8" + bytes([seed % 256]) * 128 + b"\xff\xd9"
