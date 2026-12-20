"""What can be checked without a database; the rest is in tests/production."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from fr_core.embeddings.ledger import read_removals, record_removal
from fr_ops import backup, model
from fr_ops.backup import BackupError, Store, store_from_environment

ALICE, BOB = uuid.uuid4(), uuid.uuid4()


def _store(folder: Path, keep_days: int = 30) -> Store:
    return store_from_environment({
        "BACKUP_PASSWORD": "x" * 32, "BACKUP_FOLDER": str(folder), "BACKUP_KEEP_DAYS": str(keep_days),
        "DATABASE_URL": "postgresql+psycopg://app:pw@db:5432/app",
    })


def _file(folder: Path, age: timedelta) -> Path:
    path = folder / (datetime.now(UTC) - age).strftime("face-recognition-%Y%m%dT%H%M%SZ.backup")
    path.write_bytes(b"x")
    return path


@pytest.mark.unit
def test_removals_are_remembered(tmp_path: Path) -> None:
    ledger = tmp_path / "people.jsonl"
    record_removal(str(ledger), ALICE, erase=False)
    record_removal(str(ledger), BOB, erase=True)
    record_removal(str(ledger), ALICE, erase=True)
    record_removal(str(ledger), BOB, erase=False)  # erased stays erased
    assert read_removals(ledger) == {ALICE: True, BOB: True}
    record_removal(None, ALICE, erase=True)  # not configured


@pytest.mark.unit
def test_a_line_that_was_cut_short_does_not_hide_the_next(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    ledger = tmp_path / "people.jsonl"
    ledger.write_text('{"identity_id": "12')
    record_removal(str(ledger), BOB, erase=True)
    assert read_removals(ledger) == {BOB: True}
    assert "line 1" in caplog.text


@pytest.mark.unit
def test_weak_backup_settings_are_refused(tmp_path: Path) -> None:
    good = {"BACKUP_PASSWORD": "x" * 32, "BACKUP_FOLDER": str(tmp_path), "DATABASE_URL": "postgresql://a:b@h/app"}
    assert store_from_environment(good).keep_days == 30
    for change in ({"BACKUP_PASSWORD": "short"}, {"BACKUP_FOLDER": str(tmp_path / "no")}, {"BACKUP_KEEP_DAYS": "0"}):
        with pytest.raises(BackupError):
            store_from_environment({**good, **change})


@pytest.mark.unit
def test_old_backups_go_but_the_newest_always_stays(tmp_path: Path) -> None:
    new, month, older = (_file(tmp_path, timedelta(days=d)) for d in (29, 31, 90))
    (tmp_path / "notes.txt").write_text("mine")
    backup._delete_old(_store(tmp_path), newest=new)
    assert new.exists() and not month.exists() and not older.exists() and (tmp_path / "notes.txt").exists()
    last = _file(tmp_path, timedelta(days=200))
    new.unlink()
    backup._delete_old(_store(tmp_path), newest=last)
    assert last.exists()


def _serve(store: Store, monkeypatch: pytest.MonkeyPatch, make: MagicMock, seconds: float = 0.3) -> None:
    pytest.importorskip("prometheus_client")
    monkeypatch.setattr("prometheus_client.start_http_server", lambda _port: None)
    monkeypatch.setattr("prometheus_client.Gauge", MagicMock())
    monkeypatch.setattr(backup, "make_backup", make)
    stop = threading.Event()
    thread = threading.Thread(target=backup.serve, args=(store,), kwargs={"every_hours": 24, "metrics_port": 1, "stop": stop})
    thread.start()
    time.sleep(seconds)
    stop.set()
    thread.join(5)
    assert not thread.is_alive()


@pytest.mark.unit
def test_the_service_makes_a_backup_only_when_one_is_due(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make = MagicMock(side_effect=lambda store: _file(tmp_path, timedelta()))
    _serve(_store(tmp_path), monkeypatch, make)
    assert make.call_count == 1  # none existed
    _serve(_store(tmp_path), monkeypatch, make)
    assert make.call_count == 1  # a restart does not make another one
    for path in tmp_path.glob("*.backup"):
        path.unlink()
    _file(tmp_path, timedelta(hours=25))
    _serve(_store(tmp_path), monkeypatch, make)
    assert make.call_count == 2


@pytest.mark.unit
def test_the_service_survives_a_failed_backup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make = MagicMock(side_effect=OSError("no space left"))
    _serve(_store(tmp_path), monkeypatch, make, seconds=1.5)
    assert make.call_count == 1  # waits before the next try


@pytest.mark.unit
def test_a_wrong_face_model_is_noticed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "models/buffalo_l"
    assert len(model.problems(folder)) == 5
    folder.mkdir(parents=True)
    (folder / "det_10g.onnx").write_bytes(b"something else")
    assert "det_10g.onnx has the wrong content" in model.problems(folder)
    storage = pytest.importorskip("insightface.utils.storage")
    monkeypatch.setattr(storage, "ensure_available", lambda *_a, **_k: None)
    with pytest.raises(model.ModelError, match="not the expected one"):
        model.ensure_model(tmp_path)
