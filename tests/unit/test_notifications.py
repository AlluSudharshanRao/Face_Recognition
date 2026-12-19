from __future__ import annotations

import pytest

from fr_core.db.models import NotificationChannel
from fr_core.notifications import LogNotificationDispatcher


@pytest.mark.unit
def test_log_dispatcher_returns_log_channel() -> None:
    dispatcher = LogNotificationDispatcher()
    result = dispatcher.dispatch(destination="local://log", payload={"hello": "world"})
    assert result.channel == NotificationChannel.LOG
    assert result.provider_message_id.startswith("log-")
