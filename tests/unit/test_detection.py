from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from fr_core.detection import detector as found
from fr_core.detection.detector import (
    DeterministicDetector,
    Thing,
    decode,
    get_detector,
    things_in,
)
from fr_core.detection.kinds import phrase
from fr_core.detection.voting import ThingVoter
from fr_core.settings import AppSettings
from fr_core.voting.store import THINGS, InMemoryVotingStore
from fr_ops import model

np = pytest.importorskip("numpy")

SIZE = 640
DOG, CAR, TRUCK, TABLE = 16, 2, 7, 60


def _settings(**overrides: object) -> AppSettings:
    data = {
        "DATABASE_URL": "postgresql+psycopg://app:app@localhost:5432/app",
        "REDIS_URL": "redis://localhost:6379/0",
        "KAFKA_BROKERS": "localhost:19092",
        "S3_ENDPOINT": "http://localhost:9000",
        "S3_ACCESS_KEY": "minioadmin",
        "S3_SECRET_KEY": "minioadmin",
        "S3_BUCKET_RAW": "frames-raw",
        "S3_BUCKET_CROPS": "frames-crops",
        "S3_BUCKET_EVENTS": "frames-events",
        "S3_BUCKET_MODELS": "models",
        "AUTH_MODE": "disabled",
    }
    data.update(overrides)
    return AppSettings(**data)


def _output(*guesses: tuple[int, int, int, float, float]) -> object:
    """The model's 8400 rows, all empty but these: (cell in the stride-8 grid x, y, class, objectness, class score).

    Each box is 4 cells (32 px) wide and high, centred on its cell.
    """
    out = np.zeros((8400, 85), dtype=np.float32)
    out[:, 2:4] = -10.0  # tiny boxes
    for x, y, cls, objectness, score in guesses:
        row = y * (SIZE // 8) + x
        out[row, 0:2] = 0.0  # the centre is the cell
        out[row, 2:4] = np.log(4.0)  # 4 × stride 8 = 32 px
        out[row, 4] = objectness
        out[row, 5 + cls] = score
    return out


def _decode(out: object, ratio: float = 1.0) -> list[Thing]:
    return decode(out, size=SIZE, ratio=ratio, min_confidence=0.5, width=1000, height=1000)


@pytest.mark.unit
def test_a_sure_guess_of_a_kept_kind_is_a_thing_in_the_photos_pixels() -> None:
    things = _decode(_output((10, 20, DOG, 0.95, 0.9)), ratio=0.5)
    assert [(t.kind, t.category) for t in things] == [("dog", "animal")]
    assert things[0].confidence == pytest.approx(0.855, abs=1e-3)
    # Cell (10, 20) at stride 8, 32 px wide, in a photo scaled by half: twice as far and as big.
    assert things[0].bbox == pytest.approx([(80 - 16) * 2, (160 - 16) * 2, (80 + 16) * 2, (160 + 16) * 2])


@pytest.mark.unit
def test_unsure_guesses_are_left_out_and_every_kind_the_model_knows_is_kept() -> None:
    things = _decode(_output((10, 20, DOG, 0.6, 0.6), (40, 40, TABLE, 0.99, 0.99)))
    assert [(t.kind, t.category) for t in things] == [("dining_table", "furniture")]


@pytest.mark.unit
def test_overlapping_guesses_of_one_thing_give_one_box_and_two_dogs_stay_two() -> None:
    things = _decode(_output((10, 20, DOG, 0.95, 0.9), (11, 20, DOG, 0.9, 0.9), (60, 20, DOG, 0.9, 0.8)))
    assert [t.kind for t in things] == ["dog", "dog"]
    assert things[0].confidence > things[1].confidence


@pytest.mark.unit
def test_a_truck_also_taken_for_a_car_is_only_the_surer() -> None:
    things = _decode(_output((30, 30, TRUCK, 0.9, 0.7), (30, 30, CAR, 0.9, 0.6)))
    assert [t.kind for t in things] == ["truck"]


@pytest.mark.unit
def test_the_stand_in_finds_what_the_photo_says() -> None:
    things = DeterministicDetector().detect(b"\xff\xd8 FR-THINGS:dog,2*car,zebra,unicorn; \xff\xd9")
    assert [t.kind for t in things] == ["dog", "car", "car", "zebra"]  # unicorns the model does not know
    assert DeterministicDetector().detect(b"\xff\xd8\xff\xd9") == []


@pytest.mark.unit
def test_a_person_whose_face_was_found_is_left_to_the_faces() -> None:
    class Two:
        model_name = "two"

        def detect(self, _image: bytes) -> list[Thing]:
            return [Thing("person", "person", 0.9, [0, 0, 100, 300]), Thing("person", "person", 0.8, [500, 0, 600, 300])]

    kept = things_in(Two(), b"", [[30.0, 20.0, 70.0, 60.0]])
    assert [t.bbox[0] for t in kept] == [500]  # the one turned away


@pytest.mark.unit
def test_a_failing_detector_does_not_stop_the_faces() -> None:
    class Broken:
        model_name = "broken"

        def detect(self, _image: bytes) -> list[Thing]:
            raise RuntimeError("out of memory")

    assert things_in(Broken(), b"", []) == []
    assert things_in(None, b"", []) == []


@pytest.mark.unit
def test_which_detector_the_settings_give(tmp_path: Path) -> None:
    assert get_detector(_settings(OBJECT_DETECTION="off")) is None
    assert isinstance(get_detector(_settings()), DeterministicDetector)  # the stand-in face model
    missing = str(tmp_path / "none.onnx")
    real = {"EMBEDDING_BACKEND": "insightface", "OBJECT_MODEL_PATH": missing}
    assert get_detector(_settings(**real)) is None  # said in the log, faces go on
    with pytest.raises(FileNotFoundError, match="fr_ops model"):
        get_detector(_settings(**real, OBJECT_DETECTION="yolox"))


@pytest.mark.unit
def test_the_real_model_loads_and_finds_nothing_in_grey(tmp_path: Path) -> None:
    path = found.default_model_path()
    if not path.is_file():
        pytest.skip("the model for things is not downloaded")
    cv2 = pytest.importorskip("cv2")
    grey = cv2.imencode(".jpg", np.full((480, 640, 3), 128, dtype=np.uint8))[1].tobytes()
    assert found.YoloxDetector(path).detect(grey) == []
    assert found.YoloxDetector(path).detect(b"not a photo") == []


@pytest.mark.unit
def test_phrases() -> None:
    assert [phrase("dog", 1), phrase("dog", 3), phrase("bus", 2), phrase("sheep", 2)] == ["a dog", "3 dogs", "2 buses", "2 sheep"]
    assert phrase("person", 2) == "2 people whose faces were not seen"
    assert phrase("unicorn", 1) == "unicorn"


@pytest.mark.unit
def test_more_photos_to_be_seen_in_than_the_window_holds_is_refused() -> None:
    with pytest.raises(ValueError, match="OBJECT_MIN_FRAMES"):
        _settings(OBJECT_MIN_FRAMES=6, VOTE_WINDOW_SIZE=5)


def _dog() -> list[Thing]:
    return [Thing("dog", "animal", 0.9, [0, 0, 10, 10])]


def _voter() -> ThingVoter:
    return ThingVoter(InMemoryVotingStore(prefix=THINGS), window_size=5, window_seconds=30, min_frames=2, quiet_seconds=300)


@pytest.mark.unit
def test_a_thing_seen_twice_is_reported_once_while_it_stays() -> None:
    voter, t = _voter(), 1_000_000
    assert voter.record("d", "porch", "r1", t, _dog()) == []
    assert voter.record("d", "porch", "r1", t, _dog()) == []  # the same photo again counts once
    assert voter.record("d", "porch", "r2", t + 1000, _dog()) == ["dog"]
    voter.finalize("d", "porch", ["dog"], t + 1000)
    for n in range(1, 20):  # asleep at the door for over ten minutes, a photo every 40 s
        assert voter.record("d", "porch", f"s{n}", t + 1000 + n * 40_000, _dog()) == []


@pytest.mark.unit
def test_a_thing_back_after_a_quiet_while_is_reported_again() -> None:
    voter, t = _voter(), 1_000_000
    voter.record("d", "porch", "r1", t, _dog())
    voter.finalize("d", "porch", voter.record("d", "porch", "r2", t + 1000, _dog()), t + 1000)
    later = t + 1000 + 301_000
    assert voter.record("d", "porch", "r3", later, _dog()) == []
    assert voter.record("d", "porch", "r4", later + 1000, _dog()) == ["dog"]
    assert voter.record("d", "gate", "r5", later + 2000, _dog()) == []  # every camera counts for itself


@pytest.mark.unit
def test_sightings_too_far_apart_do_not_add_up() -> None:
    voter, t = _voter(), 1_000_000
    voter.record("d", "porch", "r1", t, _dog())
    assert voter.record("d", "porch", "r2", t + 31_000, _dog()) == []


@pytest.mark.unit
def test_a_report_that_was_not_saved_is_made_again() -> None:
    voter, t = _voter(), 1_000_000
    voter.record("d", "porch", "r1", t, _dog())
    assert voter.record("d", "porch", "r2", t + 1000, _dog()) == ["dog"]  # then saving failed: no finalize
    assert voter.record("d", "porch", "r2", t + 1000, _dog()) == ["dog"]


@pytest.mark.unit
def test_the_model_for_things_is_checked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    target = tmp_path / "models/yolox_s/yolox_s.onnx"
    with pytest.raises(model.ModelError, match="not the expected one"):
        model.ensure_object_model(tmp_path, download=lambda _url, path: path.write_bytes(b"something else"))
    assert not target.exists() and not list(target.parent.iterdir())  # nothing half-downloaded is left

    monkeypatch.setattr(model, "_THINGS_SHA256", hashlib.sha256(b"the model").hexdigest())
    model.ensure_object_model(tmp_path, download=lambda _url, path: path.write_bytes(b"the model"))
    assert target.read_bytes() == b"the model"
    model.ensure_object_model(tmp_path, download=lambda *_a: pytest.fail("downloaded again"))
