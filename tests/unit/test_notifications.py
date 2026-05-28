from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import sessionmaker

from fr_core.db.models import (
    Event,
    EventType,
    Notification,
    NotificationChannel,
    NotificationStatus,
    RecognitionStatus,
)
from fr_core.notifications import LogNotificationDispatcher, persist_and_dispatch_notification
from fr_core.settings import AppSettings


@pytest.mark.unit
def test_log_dispatcher_returns_log_channel() -> None:
    dispatcher = LogNotificationDispatcher()
    result = dispatcher.dispatch(destination="local://log", payload={"hello": "world"})
    assert result.channel == NotificationChannel.LOG
    assert result.provider_message_id.startswith("log-")


@pytest.mark.integration
def test_persist_notification_is_idempotent_per_event() -> None:
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL not set")

    settings = AppSettings()
    dispatcher = LogNotificationDispatcher()
    engine = create_engine(settings.database_url, future=True)
    Session = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    event_id = uuid.uuid4()
    with Session() as session:
        session.add(
            Event(
                id=event_id,
                request_id=f"req-notify-{uuid.uuid4().hex[:8]}",
                device_id="dev-n",
                camera_name="front",
                observed_at=datetime.now(tz=UTC),
                event_type=EventType.FACE_RECOGNITION,
                recognition_status=RecognitionStatus.MATCHED,
                matched_identity_id=None,
                confidence=Decimal("0.9500"),
                raw_s3_key="raw/dev-n/front/x.jpg",
            )
        )
        session.commit()

    try:
        with Session() as session:
            first = persist_and_dispatch_notification(
                session,
                event_id=event_id,
                settings=settings,
                dispatcher=dispatcher,
            )
            session.commit()
            assert first is not None

            row = session.execute(
                select(Notification).where(Notification.event_id == event_id)
            ).scalar_one()
            assert row.status == NotificationStatus.SENT
            assert row.channel == NotificationChannel.LOG

        with Session() as session:
            second = persist_and_dispatch_notification(
                session,
                event_id=event_id,
                settings=settings,
                dispatcher=dispatcher,
            )
            session.commit()
            assert second is None
    finally:
        with engine.connect() as conn:
            conn.execute(text("DELETE FROM notifications WHERE event_id = :id"), {"id": str(event_id)})
            conn.execute(text("DELETE FROM events WHERE id = :id"), {"id": str(event_id)})
            conn.commit()
