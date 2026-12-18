"""Saving an event twice, even at the same moment, leaves one event and one notification."""

from __future__ import annotations

import threading
import uuid

import pytest
from sqlalchemy import delete, func, select

from fr_core.db.models import Event, Notification
from fr_core.notifications import build_dispatcher, persist_and_dispatch_notification
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.visit.aggregate import VisitAggregate
from fr_core.voting.types import VoteDecision, VoteResult
from fr_worker.db import session_scope
from fr_worker.events import persist_committed_event, persist_visit_event


@pytest.mark.integration
@pytest.mark.parametrize("kind", ["vote", "visit"])
def test_event_is_saved_once(kind: str) -> None:
    rid = uuid.uuid4().hex
    device = f"pytest-{rid[:8]}"
    frame = FrameIncomingMessage(request_id=rid, device_id=device, camera_name="c", timestamp_ms=1, s3_key="k")

    def save(session):
        if kind == "visit":
            visit = VisitAggregate(visit_id="v", device_id=device, camera_name="c", request_ids=[rid])
            return persist_visit_event(session, frame, aggregate=visit)
        return persist_committed_event(session, frame, decision=VoteDecision(VoteResult.COMMIT_UNKNOWN, vote_count=3))

    second: list = []

    def save_second() -> None:
        with session_scope() as session:
            second.append(save(session))

    try:
        with session_scope() as session:
            event_id, created = save(session)
            assert created
            # Starts before the first is committed, so it only finds out when it inserts.
            thread = threading.Thread(target=save_second)
            thread.start()
            thread.join(1)
            assert thread.is_alive()
        thread.join(10)
        assert second == [(event_id, False)]

        settings = AppSettings()
        for expected in (True, False):
            with session_scope() as session:
                assert save(session) == (event_id, False)
                sent = persist_and_dispatch_notification(
                    session, event_id=event_id, settings=settings, dispatcher=build_dispatcher(settings),
                )
                assert (sent is not None) is expected
        with session_scope() as session:
            assert session.scalar(select(func.count()).select_from(Event).where(Event.device_id == device)) == 1
            count = select(func.count()).select_from(Notification).where(Notification.event_id == event_id)
            assert session.scalar(count) == 1
            with pytest.raises(ValueError, match="event not found"):
                persist_and_dispatch_notification(
                    session, event_id=uuid.uuid4(), settings=settings, dispatcher=build_dispatcher(settings),
                )
    finally:
        with session_scope() as session:
            session.execute(delete(Event).where(Event.device_id == device))
