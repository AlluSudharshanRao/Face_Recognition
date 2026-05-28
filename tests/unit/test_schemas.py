from __future__ import annotations

import pytest
from pydantic import ValidationError

from fr_core.schemas import FrameIncomingMessage


@pytest.mark.unit
def test_frame_incoming_message_requires_fields() -> None:
    with pytest.raises(ValidationError):
        FrameIncomingMessage.model_validate({})


@pytest.mark.unit
def test_frame_incoming_message_round_trip() -> None:
    msg = FrameIncomingMessage(
        request_id="req_123",
        device_id="dev1",
        camera_name="front",
        timestamp_ms=1710000000000,
        s3_key="raw/dev1/front/req_123.jpg",
        location="home",
        quality_hints={"brightness": 0.5},
    )
    dumped = msg.model_dump()
    loaded = FrameIncomingMessage.model_validate(dumped)
    assert loaded.request_id == "req_123"
    assert loaded.quality_hints == {"brightness": 0.5}

