from __future__ import annotations

import pytest

from fr_ingest.video import VideoSampleError, sample_video_jpegs


@pytest.mark.unit
def test_sample_rejects_empty() -> None:
    with pytest.raises(VideoSampleError, match="empty"):
        sample_video_jpegs(b"")


@pytest.mark.unit
def test_sample_synthetic_mp4_when_opencv_available() -> None:
    cv2 = pytest.importorskip("cv2")
    import numpy as np
    import tempfile
    from pathlib import Path

    fd, raw_path = tempfile.mkstemp(suffix=".mp4")
    import os

    os.close(fd)
    path = Path(raw_path)
    try:
        writer = cv2.VideoWriter(
            str(path),
            cv2.VideoWriter_fourcc(*"mp4v"),
            10.0,
            (64, 64),
        )
        assert writer.isOpened()
        for i in range(20):
            frame = np.full((64, 64, 3), (i * 10) % 255, dtype=np.uint8)
            writer.write(frame)
        writer.release()
        data = path.read_bytes()
        frames = sample_video_jpegs(data, target_fps=2.0, max_frames=5, suffix=".mp4")
        assert 1 <= len(frames) <= 5
        assert frames[0][:2] == b"\xff\xd8"
    finally:
        try:
            path.unlink(missing_ok=True)
        except PermissionError:
            pass
