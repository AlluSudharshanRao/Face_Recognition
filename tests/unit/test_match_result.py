from __future__ import annotations

import pytest

from fr_ingest.results import format_match_outcome


@pytest.mark.unit
def test_format_matched() -> None:
    out = format_match_outcome(
        {
            "matched": True,
            "identity_id": "abc",
            "display_name": "Alice",
            "similarity": 0.95,
            "model_name": "deterministic-v1",
        }
    )
    assert out["match_status"] == "matched"
    assert out["matched"] is True
    assert out["display_name"] == "Alice"
    assert out["face_count"] == 0
    assert out["faces"] == []


@pytest.mark.unit
def test_format_unknown() -> None:
    out = format_match_outcome({"matched": False, "model_name": "deterministic-v1"})
    assert out["match_status"] == "unknown"
    assert out["matched"] is False


@pytest.mark.unit
def test_format_no_face() -> None:
    out = format_match_outcome({"matched": False, "no_face": True, "face_count": 0, "faces": []})
    assert out["match_status"] == "no_face"
    assert out["matched"] is False
    assert out["face_count"] == 0


@pytest.mark.unit
def test_format_multi_face() -> None:
    faces = [
        {
            "bbox": [0, 0, 10, 10],
            "quality": 0.9,
            "matched": True,
            "identity_id": "abc",
            "display_name": "Alice",
            "similarity": 0.95,
        },
        {"bbox": [20, 0, 30, 10], "quality": 0.7, "matched": False},
    ]
    out = format_match_outcome(
        {
            "matched": True,
            "identity_id": "abc",
            "display_name": "Alice",
            "similarity": 0.95,
            "model_name": "insightface-buffalo_l",
            "face_count": 2,
            "faces": faces,
        }
    )
    assert out["match_status"] == "matched"
    assert out["face_count"] == 2
    assert out["faces"] == faces
    assert out["identity_id"] == "abc"
