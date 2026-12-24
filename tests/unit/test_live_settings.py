"""Groups, alert rules and settings changed on the dashboard."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import UTC, datetime

import cv2
import numpy as np
import pytest

from fr_core import live_settings
from fr_core.db.models import Event, RecognitionStatus
from fr_core.settings import AppSettings
from fr_ingest.face_photos import crop


@pytest.fixture(autouse=True)
def _fresh() -> None:
    live_settings.forget()


@pytest.mark.unit
def test_changes_are_checked() -> None:
    assert live_settings.validate({"match_min_similarity": 0.5, "frame_retention_days": 0}) == {
        "match_min_similarity": 0.5, "frame_retention_days": 0}
    for bad in ({"match_min_similarity": 1.5}, {"match_min_similarity": 0.1}, {"match_min_similarity": True},
                {"match_min_similarity": "0.5"}, {"frame_retention_days": -1}, {"frame_retention_days": 4000},
                {"frame_retention_days": 1.5}, {"admin_api_token": "x"}, {"alerts": {"Boss!": {"popup": True}}},
                {"alerts": {"vip": {"popup": "yes"}}}, {"alerts": {"vip": {"email": True}}}, {"alerts": []}):
        with pytest.raises(live_settings.InvalidSetting):
            live_settings.validate(bad)


def _groups(*rows: tuple[str, bool, bool, bool, bool]) -> list[live_settings.Group]:
    """(key, popup, sound, send, hidden) each, the most urgent first."""
    return [live_settings.Group(key, key.title(), i, popup, sound, send, hidden)
            for i, (key, popup, sound, send, hidden) in enumerate(rows)]


BUILT_IN = _groups(("blocked", True, True, True, False), ("vip", True, False, True, False),
                   ("staff", False, False, False, False))


@pytest.mark.unit
def test_rules_not_given_keep_their_defaults() -> None:
    assert live_settings.alert_rules({}, BUILT_IN) == live_settings.DEFAULT_ALERTS
    rules = live_settings.alert_rules({"alerts": {"known": {"send": False}}}, BUILT_IN)
    assert rules["known"] == {"popup": False, "sound": False, "send": False} and rules["unknown"]["send"]
    # Checked before the database is read: any key a group could have; afterwards, only the groups there are.
    assert live_settings.validate({"alerts": {"g-1": {"popup": True}}}) == {"alerts": {"g-1": {"popup": True}}}
    with pytest.raises(live_settings.InvalidSetting):
        live_settings.validate({"alerts": {"g-1": {"popup": True}}}, ["blocked", "vip"])


@pytest.mark.unit
def test_a_hidden_group_raises_no_alert_whatever_its_rules() -> None:
    hidden = _groups(("blocked", True, True, True, False), ("ignored", True, True, True, True))
    rules = live_settings.alert_rules({}, hidden)
    assert rules["ignored"] == {"popup": False, "sound": False, "send": False}
    # Only people of a hidden group: not sent (a visit with nobody named still is).
    assert live_settings.decide(["ignored"], rules) == {"popup": False, "sound": False, "send": False}
    assert live_settings.decide(["ignored", "unknown"], rules)["send"]


@pytest.mark.unit
def test_a_visit_gets_every_alert_of_the_people_in_it() -> None:
    urgency = live_settings.order(BUILT_IN)
    assert urgency == ["blocked", "vip", "staff", "known", "unknown"]
    groups = {"a": ["staff"], "b": ["vip"], "c": [], "d": ["blocked"]}
    assert live_settings.categories(["a", "c"], groups, True, urgency) == ["staff", "known", "unknown"]
    assert live_settings.categories(["d", "b"], groups, False, urgency) == ["blocked", "vip"]
    # Somebody in several groups follows the first of them.
    assert live_settings.categories(["e"], {"e": ["vip", "staff"]}, False, urgency) == ["vip"]
    # A group deleted since: not a category any more.
    assert live_settings.categories(["f"], {"f": ["gone"]}, False, urgency) == []
    rules = live_settings.DEFAULT_ALERTS
    assert live_settings.decide(["staff"], rules) == {"popup": False, "sound": False, "send": False}
    assert live_settings.decide(["staff", "unknown"], rules)["send"]  # a stranger came along
    assert live_settings.decide(["blocked", "staff"], rules) == {"popup": True, "sound": True, "send": True}
    # Only unclear faces: sent as before, no pop-up.
    assert live_settings.decide([], rules) == {"popup": False, "sound": False, "send": True}


@pytest.mark.unit
def test_a_group_s_name_is_checked() -> None:
    assert live_settings.clean_name("  Family   and  friends ") == "Family and friends"
    for bad in ("", "   ", "x" * 41, "nul\x00here", "bell\x07", 7, None):
        with pytest.raises(live_settings.InvalidSetting):
            live_settings.clean_name(bad)
    assert live_settings.Group("blocked", "Blocked", 0, True, True, True, False).as_dict()["first"]


@pytest.mark.unit
def test_people_and_strangers_of_an_event() -> None:
    a, b = str(uuid.uuid4()), str(uuid.uuid4())
    visit = Event(metadata_json={"visit_id": "v", "unknown_track_count": 1,
                                 "identities": [{"identity_id": a}, {"identity_id": b}]})
    assert (live_settings.people_in(visit), live_settings.has_strangers(visit)) == ([a, b], True)
    photo = Event(metadata_json={}, matched_identity_id=uuid.UUID(a), recognition_status=RecognitionStatus.MATCHED)
    assert (live_settings.people_in(photo), live_settings.has_strangers(photo)) == ([a], False)
    nobody = Event(metadata_json=None, recognition_status=RecognitionStatus.UNKNOWN,
                   observed_at=datetime.now(UTC))
    assert (live_settings.people_in(nobody), live_settings.has_strangers(nobody)) == ([], True)


@pytest.mark.unit
def test_changed_settings_apply_and_a_broken_database_keeps_the_last_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    base = AppSettings(
        DATABASE_URL="postgresql+psycopg://app:app@localhost:5432/app", REDIS_URL="redis://localhost:6379/0",
        KAFKA_BROKERS="localhost:19092", S3_ENDPOINT="http://localhost:9000", S3_ACCESS_KEY="k", S3_SECRET_KEY="s",
        S3_BUCKET_RAW="raw", S3_BUCKET_CROPS="crops", S3_BUCKET_EVENTS="events", S3_BUCKET_MODELS="models",
        MATCH_MIN_SIMILARITY=0.4, FRAME_RETENTION_DAYS=30, AUTH_MODE="disabled",
    )
    calls: list[int] = []

    @contextmanager
    def reading():
        calls.append(1)
        yield None

    monkeypatch.setattr(live_settings, "stored", lambda session: {"match_min_similarity": 0.55})
    assert live_settings.effective(base, reading).match_min_similarity == 0.55
    assert live_settings.effective(base, reading).frame_retention_days == 30
    assert len(calls) == 1  # read again only after a few seconds

    @contextmanager
    def broken():
        raise RuntimeError("database down")
        yield

    live_settings.forget()
    assert live_settings.effective(base, broken).match_min_similarity == 0.55  # the last ones read
    live_settings._cache["values"] = {}
    live_settings.forget()
    assert live_settings.effective(base, broken) is base  # nothing read yet: the environment's


@pytest.mark.unit
def test_the_kept_face_photo_is_the_face_with_some_room() -> None:
    image = np.zeros((400, 600, 3), np.uint8)
    image[100:200, 250:350] = 255
    ok, photo = cv2.imencode(".jpg", image)
    small = cv2.imdecode(np.frombuffer(crop(photo.tobytes(), [250, 100, 350, 200]), np.uint8), cv2.IMREAD_COLOR)
    assert small.shape[:2] == (170, 170)
    assert small[85, 85].mean() > 200 and small[5, 5].mean() < 50
    assert crop(b"not a photo", [0, 0, 10, 10]) is None
    big = np.zeros((3000, 3000, 3), np.uint8)
    ok, photo = cv2.imencode(".jpg", big)
    assert max(cv2.imdecode(np.frombuffer(crop(photo.tobytes(), [500, 500, 2500, 2500]), np.uint8), 1).shape[:2]) == 256
