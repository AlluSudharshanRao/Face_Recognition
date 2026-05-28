from __future__ import annotations

import re
from datetime import datetime, timezone


_SAFE = re.compile(r"[^a-zA-Z0-9._-]+")


def _slug(s: str) -> str:
    s = s.strip()
    if not s:
        return "unknown"
    return _SAFE.sub("_", s)[:80]


def raw_frame_key(*, device_id: str, camera_name: str, request_id: str, timestamp_ms: int) -> str:
    dt = datetime.fromtimestamp(timestamp_ms / 1000.0, tz=timezone.utc)
    yyyy_mm_dd = dt.strftime("%Y/%m/%d")
    return f"raw/{_slug(device_id)}/{_slug(camera_name)}/{yyyy_mm_dd}/{request_id}.jpg"

