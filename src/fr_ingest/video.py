"""Sample JPEG frames from an uploaded short video clip (requires opencv)."""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path


class VideoSampleError(Exception):
    """Raised when a video cannot be decoded or yields no frames."""


@dataclass(frozen=True)
class VideoSample:
    frames: list[tuple[int, bytes]]  # (milliseconds into the clip, JPEG)
    duration_ms: int
    interval_ms: int
    complete: bool  # False when the file ends or breaks before its stated length


def sample_video(
    video_bytes: bytes,
    *,
    target_fps: float = 2.0,
    max_frames: int = 240,
    jpeg_quality: int = 85,
    suffix: str = ".mp4",
) -> VideoSample:
    """Take JPEGs from the whole clip, at ``target_fps`` or less often if it is long.

    Requires the ``[ml]`` extra (``opencv-python-headless``).
    """
    if not video_bytes:
        raise VideoSampleError("empty video upload")
    if target_fps <= 0 or max_frames < 1:
        raise ValueError("target_fps and max_frames must be positive")

    try:
        import cv2
    except ImportError as exc:
        raise VideoSampleError(
            'video sampling requires opencv: pip install -e ".[ml]"'
        ) from exc

    fd, path = tempfile.mkstemp(suffix=suffix if suffix.startswith(".") else f".{suffix}")
    os.close(fd)
    cap = None
    try:
        Path(path).write_bytes(video_bytes)
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            raise VideoSampleError("could not open video (unsupported or corrupt)")

        stated_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
        stated_ms = float(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0) / stated_fps * 1000 if stated_fps > 0 else 0.0
        # Browser recordings often claim 1000 fps, so use the rate only to fill in missing times.
        frame_ms = 1000 / stated_fps if 1 <= stated_fps <= 240 else 1000 / 30

        interval = 1000 / target_fps
        frames: list[tuple[int, bytes]] = []
        position = -frame_ms
        due = 0.0
        while cap.grab():
            reported = float(cap.get(cv2.CAP_PROP_POS_MSEC) or 0.0)
            position = reported if reported > position else max(0.0, position + frame_ms)
            if position < due - 1:  # times are not exact to the millisecond
                continue
            ok, frame = cap.retrieve()
            if not ok:
                continue
            ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality])
            if not ok:
                continue
            frames.append((int(position), encoded.tobytes()))
            if len(frames) > max_frames:
                # Too long for this rate: keep every other frame so the rest still fits.
                frames = frames[::2]
                interval *= 2
            # The next point on a fixed grid, so that small delays do not add up.
            due = ((position + 1) // interval + 1) * interval
        if not frames:
            raise VideoSampleError("no frames decoded from video")

        duration = position + frame_ms
        return VideoSample(
            frames=frames,
            duration_ms=int(duration),
            interval_ms=int(interval),
            complete=stated_ms - duration <= max(1000.0, stated_ms * 0.1),
        )
    finally:
        if cap is not None:
            cap.release()
        try:
            os.unlink(path)
        except OSError:
            pass
