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


@pytest.mark.unit
def test_format_unknown() -> None:
    out = format_match_outcome({"matched": False, "model_name": "deterministic-v1"})
    assert out["match_status"] == "unknown"
    assert out["matched"] is False


@pytest.mark.unit
def test_format_no_face() -> None:
    out = format_match_outcome({"matched": False, "no_face": True})
    assert out["match_status"] == "no_face"
    assert out["matched"] is False
