"""Wire formats shared across services (Kafka, internal APIs)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class FrameIncomingMessage(BaseModel):
    """Payload on topic `frames.incoming` after ingestion validates a frame."""

    request_id: str = Field(..., description="Correlation id returned to the device (202 body).")
    device_id: str
    camera_name: str
    timestamp_ms: int = Field(..., description="Epoch milliseconds from device or server clock.")
    s3_key: str = Field(..., description="Object key in raw-frames bucket (not inline bytes).")
    location: str | None = None
    quality_hints: dict[str, Any] | None = Field(
        default=None,
        description="Cheap hints from ingestion (brightness, etc.).",
    )
