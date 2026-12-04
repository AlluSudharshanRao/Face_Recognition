"""Sample JPEG frames from an uploaded short video clip (requires opencv)."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path


class VideoSampleError(Exception):
    """Raised when a video cannot be decoded or yields no frames."""


def sample_video_jpegs(
    video_bytes: bytes,
    *,
    target_fps: float = 2.0,
    max_frames: int = 30,
    jpeg_quality: int = 85,
    suffix: str = ".mp4",
) -> list[bytes]:
    """Decode ``video_bytes`` and return up to ``max_frames`` JPEG payloads.

    Frames are taken at roughly ``target_fps`` based on the container FPS.
    Requires the ``[ml]`` extra (``opencv-python-headless``).
    """
    if not video_bytes:
        raise VideoSampleError("empty video upload")
    if max_frames < 1:
        return []

    try:
        import cv2
    except ImportError as exc:
        raise VideoSampleError(
            'video sampling requires opencv: pip install -e ".[ml]"'
        ) from exc

    jpeg_quality = max(1, min(100, int(jpeg_quality)))
    if not suffix.startswith("."):
        suffix = f".{suffix}"
    if not suffix:
        suffix = ".mp4"

    fd, path = tempfile.mkstemp(suffix=suffix)
    os.close(fd)
    cap = None
    try:
        Path(path).write_bytes(video_bytes)
        cap = cv2.VideoCapture(path)
        if not cap.isOpened():
            raise VideoSampleError("could not open video (unsupported or corrupt)")

        native_fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0) or 30.0
        step = 1
        if target_fps > 0:
            step = max(1, int(round(native_fps / float(target_fps))))

        frames: list[bytes] = []
        index = 0
        while len(frames) < max_frames:
            ok, frame = cap.read()
            if not ok:
                break
            if index % step == 0:
                ok_enc, buf = cv2.imencode(
                    ".jpg",
                    frame,
                    [int(cv2.IMWRITE_JPEG_QUALITY), jpeg_quality],
                )
                if ok_enc:
                    frames.append(buf.tobytes())
            index += 1
        if not frames:
            raise VideoSampleError("no frames decoded from video")
        return frames
    finally:
        if cap is not None:
            cap.release()
        try:
            os.unlink(path)
        except OSError:
            pass
