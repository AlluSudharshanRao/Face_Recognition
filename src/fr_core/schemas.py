"""Wire formats shared across services (Kafka, internal APIs)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


MAX_FRAME_TIMESTAMP_MS = 253_402_300_799_999

# Match the Postgres column sizes, so the worker never receives a value it cannot store.
MAX_DEVICE_ID_CHARS = 100
MAX_CAMERA_NAME_CHARS = 100
MAX_LOCATION_CHARS = 200
MAX_VISIT_ID_CHARS = 100
# Postgres text and JSONB cannot hold NUL characters.
NO_NUL_PATTERN = r"^[^\x00]*$"


class FrameIncomingMessage(BaseModel):
    """Payload on topic `frames.incoming` after ingestion validates a frame."""

    request_id: str = Field(..., description="Correlation id returned to the device (202 body).")
    device_id: str
    camera_name: str
    timestamp_ms: int = Field(
        ..., ge=0, le=MAX_FRAME_TIMESTAMP_MS, description="Epoch milliseconds from device or server clock.",
    )
    s3_key: str = Field(..., description="Object key in raw-frames bucket (not inline bytes).")
    location: str | None = None
    quality_hints: dict[str, Any] | None = Field(
        default=None,
        description="Cheap hints from ingestion (brightness, etc.).",
    )
    visit_id: str | None = Field(
        default=None,
        description="Optional wake-burst id; frames sharing this id aggregate into one visit event.",
    )
    visit_end: bool = Field(
        default=False,
        description="When true with visit_id, finalize the visit (one event + one notify).",
    )
