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


class _NoWait:
    """A stop signal whose waits pass at once on the test's clock, and are noted."""

    def __init__(self, sweep, *, stopped: bool = False) -> None:
        self.clock = sweep[3]
        self.waits: list[float] = []
        self.stopped = stopped

    def wait(self, seconds: float) -> bool:
        self.waits.append(seconds)
        self.clock["now"] += seconds
        return self.stopped


@pytest.fixture
def sweep(monkeypatch: pytest.MonkeyPatch):
    """The worker's deleting, with made-up results: how many each call deletes, and a clock."""
    calls = {"strangers": 0, "audit": 0}
    plan = {"strangers": [0], "audit": [0]}
    clock = {"now": 0.0}

    def strangers_done(_session, **_kw):
        calls["strangers"] += 1
        clock["now"] += 1.0
        done = plan["strangers"][min(calls["strangers"], len(plan["strangers"])) - 1]
        return done if isinstance(done, dict) else {"events": done, "photos": 0, "faces": 0}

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
    return calls, plan, settings, clock


def test_deleting_stops_after_its_time_and_says_more_is_left(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"] = [strangers.BATCH]  # always a full batch: a long backlog
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5, pause_s=0, stop=_NoWait(sweep)) is True
    assert calls["strangers"] == 3 and calls["audit"] == 0  # 1 s each, and 1 s rest after each: stops after 5 s


def test_after_the_visitors_the_audit_rows_are_deleted_within_the_same_time(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"] = [strangers.BATCH, 3]
    plan["audit"] = [retention.BATCH] * 10
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5, pause_s=0, stop=_NoWait(sweep)) is True
    assert calls["strangers"] == 2 and calls["audit"] == 2


def test_with_nothing_more_to_delete_the_next_round_is_in_an_hour(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"], plan["audit"] = [10], [5]
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5, pause_s=0, stop=_NoWait(sweep)) is False
    assert calls == {"strangers": 1, "audit": 1}


def test_a_failure_waits_for_the_next_round(sweep, monkeypatch: pytest.MonkeyPatch) -> None:
    _calls, _plan, settings, _clock = sweep

    def broken(_session, **_kw):
        raise RuntimeError("database gone")

    monkeypatch.setattr(worker.strangers, "delete_old", broken)
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5, pause_s=0, stop=_NoWait(sweep)) is False


def test_a_full_batch_of_old_unknown_faces_also_means_more_is_left(sweep) -> None:
    calls, plan, settings, _clock = sweep
    # Few visits left, but unknown faces of visits that stay: deleted a batch at a time too.
    plan["strangers"] = [{"events": 2, "photos": 0, "faces": strangers.FACE_BATCH}, {"events": 0, "photos": 0, "faces": 7}]
    assert worker._delete_old_strangers(settings, s3=None, budget_s=5, pause_s=0, stop=_NoWait(sweep)) is False
    assert calls == {"strangers": 2, "audit": 1}
    assert strangers.more_left({"events": strangers.BATCH, "faces": 0})
    assert not strangers.more_left({"events": strangers.BATCH - 1, "faces": strangers.FACE_BATCH - 1})


def test_a_stopping_worker_ends_its_deleting_between_batches(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"] = [strangers.BATCH]
    stop = _NoWait(sweep, stopped=True)
    assert worker._delete_old_strangers(settings, s3=None, budget_s=60, pause_s=5, stop=stop) is True
    assert calls["strangers"] == 1  # the rest after the first batch ends at once


def test_after_each_batch_it_rests_as_long_as_the_batch_took(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"] = [strangers.BATCH, strangers.BATCH, 0]
    stop = _NoWait(sweep)
    assert worker._delete_old_strangers(settings, s3=None, budget_s=60, pause_s=0.2, stop=stop) is False
    assert stop.waits == [1.0, 1.0]  # each batch took 1 s on the test's clock: half the time for the photos


def test_while_the_photos_are_late_nothing_is_deleted(sweep) -> None:
    calls, plan, settings, _clock = sweep
    plan["strangers"] = [strangers.BATCH, 0]
    late = iter([3.0, 2.0, 0.5])  # seconds the worker's photos waited, as seen after the first batch
    stop = _NoWait(sweep)
    assert worker._delete_old_strangers(settings, s3=None, budget_s=60, pause_s=0, stop=stop,
                                        photos_late=lambda: next(late)) is False
    assert stop.waits == [1.0, 1.0, 1.0] and calls["strangers"] == 2  # waited twice for the cameras
    # Photos late until the round's time is up: the round ends, and comes back later.
    plan["strangers"] = [strangers.BATCH]
    calls["strangers"] = 0
    assert worker._delete_old_strangers(settings, s3=None, budget_s=10, pause_s=0, stop=_NoWait(sweep),
                                        photos_late=lambda: 9.0) is True
    assert calls["strangers"] == 1
