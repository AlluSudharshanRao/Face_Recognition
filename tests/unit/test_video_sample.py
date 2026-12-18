from __future__ import annotations

from pathlib import Path

import pytest

from fr_ingest.video import VideoSampleError, sample_video


@pytest.fixture
def clip(tmp_path: Path):
    """Make a clip whose brightness rises steadily, so each frame shows when it was taken."""
    cv2 = pytest.importorskip("cv2")
    import numpy as np

    def make(seconds: float, fps: float = 10.0) -> bytes:
        path = tmp_path / "clip.mp4"
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, (64, 64))
        assert writer.isOpened()
        total = int(seconds * fps)
        for i in range(total):
            writer.write(np.full((64, 64, 3), int(i / total * 250), dtype=np.uint8))
        writer.release()
        return path.read_bytes()

    return make


def _brightness(jpeg: bytes) -> float:
    import cv2
    import numpy as np

    return float(cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE).mean())


@pytest.mark.unit
def test_sample_rejects_empty_and_unreadable() -> None:
    with pytest.raises(VideoSampleError, match="empty"):
        sample_video(b"")
    pytest.importorskip("cv2")
    with pytest.raises(VideoSampleError, match="could not open"):
        sample_video(b"not a video")


@pytest.mark.unit
@pytest.mark.parametrize("options", [{"target_fps": 0}, {"max_frames": 0}])
def test_sample_rejects_impossible_options(options: dict) -> None:
    with pytest.raises(ValueError, match="positive"):
        sample_video(b"x", **options)


@pytest.mark.unit
def test_short_clip_is_sampled_at_the_target_rate(clip) -> None:
    sample = sample_video(clip(2), target_fps=2.0, max_frames=10)
    assert [t for t, _ in sample.frames] == [0, 500, 1000, 1500]
    assert (sample.duration_ms, sample.interval_ms, sample.complete) == (2000, 500, True)
    assert sample.frames[0][1][:2] == b"\xff\xd8"


@pytest.mark.unit
@pytest.mark.parametrize("seconds", [31, 60, 95])
def test_long_clip_is_covered_to_the_end(clip, seconds: int) -> None:
    sample = sample_video(clip(seconds), target_fps=2.0, max_frames=30)
    times = [t for t, _ in sample.frames]
    assert 15 <= len(times) <= 30
    assert times[0] == 0
    assert seconds * 1000 - times[-1] <= sample.interval_ms
    assert max(b - a for a, b in zip(times, times[1:], strict=False)) <= sample.interval_ms + 100
    assert _brightness(sample.frames[-1][1]) > 225  # really a picture from the end
    assert sample.complete


@pytest.mark.unit
def test_single_frame_budget(clip) -> None:
    assert len(sample_video(clip(5), max_frames=1).frames) == 1


class _Capture:
    """A decoder that reports whatever times and rates the test wants."""

    def __init__(self, times: list[float], fps: float, count: float, broken: set[int] = frozenset()) -> None:
        self.times, self.fps, self.count, self.broken, self.i = times, fps, count, broken, -1

    def isOpened(self) -> bool:
        return True

    def release(self) -> None:
        pass

    def get(self, prop: int) -> float:
        import cv2

        if prop == cv2.CAP_PROP_POS_MSEC:
            return self.times[self.i]
        return self.fps if prop == cv2.CAP_PROP_FPS else self.count

    def grab(self) -> bool:
        self.i += 1
        return self.i < len(self.times)

    def retrieve(self):
        import numpy as np

        return self.i not in self.broken, np.zeros((8, 8, 3), np.uint8)


@pytest.fixture
def decoder(monkeypatch: pytest.MonkeyPatch):
    cv2 = pytest.importorskip("cv2")
    return lambda *args, **kwargs: monkeypatch.setattr(cv2, "VideoCapture", lambda _p: _Capture(*args, **kwargs))


@pytest.mark.unit
def test_browser_recording_with_a_wrong_frame_rate(decoder) -> None:
    decoder([i * 40.0 for i in range(250)], 1000.0, 10_000.0)  # 10 s of real 25 fps video
    sample = sample_video(b"x", target_fps=2.0)
    assert len(sample.frames) == 20
    assert sample.complete


@pytest.mark.unit
def test_decoder_without_timestamps(decoder) -> None:
    decoder([0.0] * 100, 10.0, 100.0)
    sample = sample_video(b"x", target_fps=2.0)
    assert (len(sample.frames), sample.duration_ms) == (20, 10_000)


@pytest.mark.unit
@pytest.mark.parametrize("fps", [5.0, 7.0, 12.5, 23.976, 29.97, 60.0])
def test_odd_frame_rates_do_not_slow_the_sampling(decoder, fps: float) -> None:
    decoder([i * 1000 / fps for i in range(int(60 * fps))], fps, int(60 * fps))
    assert len(sample_video(b"x", target_fps=2.0).frames) == 120


@pytest.mark.unit
def test_damaged_frames_are_replaced_by_the_next_good_one(decoder) -> None:
    decoder([i * 100.0 for i in range(20)], 10.0, 20.0, broken={0, 5})
    assert [t for t, _ in sample_video(b"x", target_fps=2.0).frames] == [100, 600, 1000, 1500]


@pytest.mark.unit
def test_video_that_stops_early_is_reported(decoder) -> None:
    decoder([i * 100.0 for i in range(50)], 10.0, 600.0)  # says 60 s, readable for 5 s
    sample = sample_video(b"x")
    assert not sample.complete
    assert sample.duration_ms == 5000


@pytest.mark.unit
def test_video_with_nothing_readable(decoder) -> None:
    decoder([], 10.0, 600.0)
    with pytest.raises(VideoSampleError, match="no frames"):
        sample_video(b"x")


@pytest.mark.unit
def test_missing_opencv_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(__import__("sys").modules, "cv2", None)
    with pytest.raises(VideoSampleError, match="requires opencv"):
        sample_video(b"x")
