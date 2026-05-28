"""Notification dispatch backends (log stub for local dev)."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from fr_core.db.models import NotificationChannel
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.notifications")


@dataclass(frozen=True, slots=True)
class DispatchResult:
    provider_message_id: str
    channel: NotificationChannel


class NotificationDispatcher(Protocol):
    def dispatch(self, *, destination: str, payload: dict[str, Any]) -> DispatchResult:
        ...


class LogNotificationDispatcher:
    """Local stub: log JSON payload instead of calling FCM/APNs/SMS."""

    def dispatch(self, *, destination: str, payload: dict[str, Any]) -> DispatchResult:
        message_id = f"log-{uuid.uuid4().hex}"
        logger.info(
            "notification dispatched",
            extra={
                "destination": destination,
                "provider_message_id": message_id,
                "payload": json.dumps(payload, default=str),
            },
        )
        return DispatchResult(provider_message_id=message_id, channel=NotificationChannel.LOG)


def build_dispatcher(settings: AppSettings) -> NotificationDispatcher:
    channel = settings.notification_channel
    if channel == NotificationChannel.LOG:
        return LogNotificationDispatcher()
    raise ValueError(f"unsupported notification channel: {channel.value}")
