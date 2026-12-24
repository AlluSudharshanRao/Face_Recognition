"""Round C parts that need no database: passwords, roles, the access record's choices, ZIP reading,
the unknown-visitor setting and which faces are kept for search by photo."""

from __future__ import annotations

import io
import uuid
import zipfile
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException

from fr_core import event_faces, live_settings, strangers
from fr_core.voting.types import SeenFace, VoteDecision, VoteResult
from fr_ingest import accounts, dashboard_people


@pytest.mark.unit
def test_passwords_are_kept_as_slow_salted_hashes() -> None:
    first, second = accounts.hash_password("a long password"), accounts.hash_password("a long password")
    assert first != second and first.startswith("scrypt$") and "a long password" not in first
    assert accounts.verify_password("a long password", first)
    assert not accounts.verify_password("a long passwore", first)
    assert not accounts.verify_password("anything", "garbage") and not accounts.verify_password("x", "")
    assert not accounts.verify_password("x", accounts._NOBODY)


@pytest.mark.unit
@pytest.mark.parametrize(("password", "problem"), [
    ("short", "10 characters"), ("x" * 201, "200 characters"), ("asha.rao01", "harder to guess"), ("password12", "harder to guess"),
])
def test_weak_passwords_are_refused(password: str, problem: str) -> None:
    with pytest.raises(accounts.AccountError, match=problem):
        accounts.check_password(password, "asha.rao01")
    accounts.check_password("Fine-and-long-123", "asha.rao01")


@pytest.mark.unit
def test_user_names_are_plain_and_lower_case() -> None:
    assert accounts.clean_username("  Asha.Rao ") == "asha.rao"
    for wrong in ("ab", "with space", "a/b", "x" * 61, "ünï"):
        with pytest.raises(accounts.AccountError):
            accounts.clean_username(wrong)


@pytest.mark.unit
def test_each_role_may_do_what_the_one_before_may() -> None:
    viewer, operator, admin = (accounts.Actor("x", role, "account") for role in accounts.ROLES)
    assert viewer.may("viewer") and not viewer.may("operator") and not viewer.may("admin")
    assert operator.may("viewer") and operator.may("operator") and not operator.may("admin")
    assert admin.may("viewer") and admin.may("operator") and admin.may("admin")


def _request(method: str, path: str, **query: str) -> Any:
    return SimpleNamespace(method=method, url=SimpleNamespace(path=path), query_params=query)


@pytest.mark.unit
def test_the_access_record_keeps_changes_and_what_shows_photos_or_many_visits() -> None:
    recorded = accounts._recorded
    assert recorded(_request("POST", "/identities/register"))
    assert recorded(_request("DELETE", "/identities/x"))
    assert recorded(_request("GET", "/dashboard/api/events/x/photo"))
    assert not recorded(_request("GET", "/dashboard/api/events/x/photo", size="small"))
    assert recorded(_request("GET", "/dashboard/api/events/x/frames/3/photo"))  # a moment of a video, opened
    assert not recorded(_request("GET", "/dashboard/api/events/x/frames/3/photo", track="t1"))  # the faces in its list
    assert recorded(_request("GET", "/dashboard/api/events/x/photo", track="t1"))  # no way round the record of a photo
    assert recorded(_request("GET", "/dashboard/api/events.csv"))
    assert recorded(_request("GET", "/dashboard/api/people/x/consent"))
    assert not recorded(_request("GET", "/dashboard/api/alerts"))  # asked every few seconds
    assert not recorded(_request("GET", "/dashboard/api/overview"))
    assert not recorded(_request("POST", "/dashboard/api/live"))  # several times a second
    assert not recorded(_request("POST", "/dashboard/api/live/record"))


def _zip(files: dict[str, bytes]) -> io.BytesIO:
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    data.seek(0)
    return data


@pytest.mark.unit
def test_a_zip_with_a_folder_per_person() -> None:
    people, skipped = dashboard_people.read_zip(_zip({
        "staff/Asha Rao/1.jpg": b"a1", "staff/Asha Rao/2.JPG": b"a2", "staff/bala_k/x.png": b"b",
        "staff/notes.docx": b"n", "__MACOSX/staff/._1.jpg": b"junk", "staff/.DS_Store": b"junk",
    }), max_photo_bytes=100)
    assert list(people) == ["Asha Rao", "bala k"]
    assert [name for name, _ in people["Asha Rao"]] == ["staff/Asha Rao/1.jpg", "staff/Asha Rao/2.JPG"]
    assert skipped == [{"file": "staff/notes.docx", "reason": "not a JPEG or PNG photo"}]


@pytest.mark.unit
def test_a_zip_of_photos_named_after_the_people() -> None:
    people, skipped = dashboard_people.read_zip(_zip({
        "photos/Asha Rao.jpg": b"a1", "photos/Asha Rao 2.jpg": b"a2", "photos/asha rao (3).jpg": b"a3",
        "photos/Bala-2.jpg": b"b", "photos/7.jpg": b"no name", "photos/big.jpg": b"x" * 101,
    }), max_photo_bytes=100)
    assert {name: len(files) for name, files in people.items()} == {"Asha Rao": 3, "Bala": 1}
    reasons = {entry["file"]: entry["reason"] for entry in skipped}
    assert reasons["photos/7.jpg"] == "no name in the folder or file name"
    assert reasons["photos/big.jpg"].startswith("larger than")


@pytest.mark.unit
def test_a_zip_that_lies_about_sizes_or_has_too_much_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    # A "ZIP bomb": a few bytes that unpack to megabytes are not unpacked.
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("Asha.jpg", bytes(5_000_000))
    assert len(bomb.getvalue()) < 10_000
    bomb.seek(0)
    people, skipped = dashboard_people.read_zip(bomb, max_photo_bytes=100)
    assert not people and skipped[0]["reason"].startswith("larger than")
    with pytest.raises(HTTPException) as refused:
        dashboard_people.read_zip(io.BytesIO(b"not a zip"), max_photo_bytes=100)
    assert refused.value.status_code == 422
    monkeypatch.setattr(dashboard_people, "IMPORT_MAX_PHOTOS", 2)
    with pytest.raises(HTTPException, match="more than 2 photos"):
        dashboard_people.read_zip(_zip({f"p/{i}/a.jpg": b"x" for i in range(3)}), max_photo_bytes=100)
    monkeypatch.setattr(dashboard_people, "IMPORT_MAX_ENTRIES", 2)
    with pytest.raises(HTTPException, match="more than 2 files"):
        dashboard_people.read_zip(_zip({f"{i}.txt": b"x" for i in range(3)}), max_photo_bytes=100)


@pytest.mark.unit
def test_a_zip_with_paths_outside_it_is_not_followed() -> None:
    people, _ = dashboard_people.read_zip(_zip({"../evil/Asha.jpg": b"a", "ok/Bala/1.jpg": b"b", "ok/Chen/1.jpg": b"c"}),
                                          max_photo_bytes=100)
    assert list(people) == ["Bala", "Chen"]


@pytest.mark.unit
def test_unknown_visitors_are_kept_within_limits() -> None:
    assert live_settings.validate({"unknown_retention_days": 30}) == {"unknown_retention_days": 30}
    for wrong in (-1, 3651, 1.5, True, "30"):
        with pytest.raises(live_settings.InvalidSetting):
            live_settings.validate({"unknown_retention_days": wrong})
    assert strangers.delete_old(None, days=0, s3=None, bucket="b") == {"events": 0, "photos": 0, "faces": 0}  # type: ignore[arg-type]


@pytest.mark.unit
def test_the_faces_kept_for_search_are_the_reported_ones() -> None:
    added: list[Any] = []
    session = SimpleNamespace(add=added.append, flush=lambda: None)
    alice, bob = uuid.uuid4(), uuid.uuid4()
    faces = [SeenFace([1.0], alice), SeenFace([2.0], bob), SeenFace([3.0], None), SeenFace([4.0], None, clear=False)]
    event = uuid.uuid4()
    assert event_faces.save_for_vote(session, event, VoteDecision(VoteResult.COMMIT_MATCH, identity_id=alice), faces,
                                     model_name="m") == 1
    assert (added[0].identity_id, added[0].embedding) == (alice, [1.0])
    added.clear()
    assert event_faces.save_for_vote(session, event, VoteDecision(VoteResult.COMMIT_UNKNOWN), faces, model_name="m") == 1
    assert (added[0].identity_id, added[0].embedding) == (None, [3.0])  # the unclear face is not kept


@pytest.mark.unit
def test_a_zip_photo_that_fails_shows_only_words_meant_for_the_sender(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    from collections import OrderedDict

    from fr_core.embeddings.embedder import FaceNotFoundError
    from fr_core.embeddings.quality import PhotoNotUsableError

    raised = {
        "library.jpg": ValueError("internal detail: /srv/models/buffalo_l/w600k_r50.onnx shape (1, 3, 112, 112)"),
        "noface.jpg": FaceNotFoundError("no face"),
        "small.jpg": PhotoNotUsableError("the face is too small; move closer to the camera"),
    }
    names = iter(["library.jpg", "noface.jpg", "small.jpg"])

    def face(_embedder: Any, _photo: bytes) -> Any:
        raise raised[next(names)]

    monkeypatch.setattr(dashboard_people, "get_embedder", lambda _s: SimpleNamespace(model_name="m"))
    monkeypatch.setattr(dashboard_people, "_photo_bytes", lambda name, data, _max: (
        (_ for _ in ()).throw(dashboard_people.PhotoProblem("the file is not a JPEG")) if name == "broken.jpg" else data))
    monkeypatch.setattr(dashboard_people, "reference_face", face)
    settings = SimpleNamespace(match_min_similarity=0.4, identity_max_photos=5, ingest_max_upload_bytes=100)
    people = OrderedDict(Ana=[("broken.jpg", b"x"), ("library.jpg", b"x"), ("noface.jpg", b"x"), ("small.jpg", b"x")])
    with caplog.at_level("WARNING", logger="fr_ingest.dashboard_people"):
        report = dashboard_people.import_people(people, settings=settings, s3=None, actor="a", method="written",
                                                group=None, source="z.zip")
    assert [p["problem"] for p in report[0]["problems"]] == [
        "the file is not a JPEG", "the photo could not be read", "no face found",
        "the face is too small; move closer to the camera",
    ]
    assert report[0]["identity_id"] is None
    logged = [r for r in caplog.records if r.getMessage() == "a photo of a ZIP could not be used"]
    assert len(logged) == 1 and "internal detail" in str(logged[0].exc_info[1])  # the details are in the log only
