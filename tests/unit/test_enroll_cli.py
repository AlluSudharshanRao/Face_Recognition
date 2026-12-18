from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fr_core import enroll
from fr_core.embeddings.quality import PhotoNotUsableError
from fr_core.embeddings.registration import RegistrationConflict


@pytest.mark.unit
def test_enroll_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    register = MagicMock(return_value={"identity_id": "00000000-0000-0000-0000-000000000001"})
    monkeypatch.setattr(enroll, "AppSettings", MagicMock())
    monkeypatch.setattr(enroll, "get_embedder", MagicMock())
    monkeypatch.setattr(enroll, "session_scope", MagicMock())
    monkeypatch.setattr(enroll, "log_enroll_run", MagicMock())
    monkeypatch.setattr(enroll, "embed_reference_photo", MagicMock(return_value=[1.0]))
    monkeypatch.setattr(enroll, "register_face", register)

    assert enroll.main(["--name", "Alice", "--image", str(photo), "--separate-person"]) == 0
    assert register.call_args.kwargs["separate_person"] is True
    assert capsys.readouterr().out.strip().endswith("0001")

    register.side_effect = RegistrationConflict("name_in_use", "name taken")
    assert enroll.main(["--name", "Alice", "--image", str(photo)]) == 3
    assert "--separate-person" in capsys.readouterr().err

    monkeypatch.setattr(enroll, "embed_reference_photo", MagicMock(side_effect=PhotoNotUsableError("blurry")))
    assert enroll.main(["--name", "Alice", "--image", str(photo)]) == 2
    assert enroll.main(["--name", "Alice", "--image", str(tmp_path / "none.jpg")]) == 1
