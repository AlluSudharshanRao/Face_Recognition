from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pytest

from fr_core import retention, strangers
from fr_worker import worker

pytestmark = pytest.mark.unit


def test_audit_rows_are_kept_at_least_as_long_as_the_photos_they_lead_to() -> None:
    assert retention.audit_days(audit_retention_days=30, frame_retention_days=30) == 31
    assert retention.audit_days(audit_retention_days=90, frame_retention_days=30) == 90
    assert retention.audit_days(audit_retention_days=7, frame_retention_days=60) == 61
    # Photos kept for ever: their audit rows too, or erasing a person could not find them.
    assert retention.audit_days(audit_retention_days=30, frame_retention_days=0) == 0
    assert retention.audit_days(audit_retention_days=0, frame_retention_days=30) == 0


def test_nothing_is_deleted_when_kept_for_ever() -> None:
    assert retention.delete_old_audit(None, days=0) == 0  # type: ignore[arg-type]


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch):
    """The worker's deleting, with made-up results: how many each call deletes, and a clock."""
    calls = {"strangers": 0, "audit": 0}
    plan = {"strangers": [0], "audit": [0]}
    clock = {"now": 0.0}

    def strangers_done(_session, **_kw):
        calls["strangers"] += 1
        clock["now"] += 1.0
        return {"events": plan["strangers"][min(calls["strangers"], len(plan["strangers"])) - 1], "photos": 0, "faces": 0}

    def audit_done(_session, **_kw):
        calls["audit"] += 1
        clock["now"] += 1.0
        return plan["audit"][min(calls["audit"], len(plan["audit"])) - 1]

    monkeypatch.setattr(worker.strangers, "delete_old", strangers_done)
    monkeypatch.setattr(worker.retention, "delete_old_audit", audit_done)
    monkeypatch.setattr(worker.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(worker.db, "session_scope", contextlib.nullcontext)
    monkeypatch.setattr(worker.live_settings, "effective",
                        lambda settings, _open: SimpleNamespace(unknown_retention_days=20, frame_retention_days=30))
    settings = SimpleNamespace(s3_bucket_raw="raw", audit_retention_days=30)
    return calls, plan, settings


def test_deleting_stops_after_its_time_and_says_more_is_left(sweep) -> None:
    calls, plan, settings = sweep
    plan["strangers"] = [strangers.BATCH]  # always a full batch: a long backlog
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5) is True
    assert calls["strangers"] == 6 and calls["audit"] == 0  # 1 s each: stops just after 5 s


def test_after_the_visitors_the_audit_rows_are_deleted_within_the_same_time(sweep) -> None:
    calls, plan, settings = sweep
    plan["strangers"] = [strangers.BATCH, 3]
    plan["audit"] = [retention.BATCH] * 10
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5) is True
    assert calls["strangers"] == 2 and calls["audit"] == 4


def test_with_nothing_more_to_delete_the_next_round_is_in_an_hour(sweep) -> None:
    calls, plan, settings = sweep
    plan["strangers"], plan["audit"] = [10], [5]
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5) is False
    assert calls == {"strangers": 1, "audit": 1}


def test_a_failure_waits_for_the_next_round(sweep, monkeypatch: pytest.MonkeyPatch) -> None:
    _calls, _plan, settings = sweep

    def broken(_session, **_kw):
        raise RuntimeError("database gone")

    monkeypatch.setattr(worker.strangers, "delete_old", broken)
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5) is False
