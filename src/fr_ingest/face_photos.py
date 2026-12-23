"""A small photo of each person's face, kept from the photo they were registered with.

The dashboard shows it next to the camera's photo, so that a match can be checked at a glance.
It is not used for recognition, and it is deleted when the person is removed.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import cv2
import numpy as np
from botocore.exceptions import BotoCoreError, ClientError

from fr_core.db.models import Identity
from fr_core.settings import AppSettings
from fr_worker.db import session_scope

logger = logging.getLogger("fr_ingest.face_photos")

SIDE = 256
# Some room around the face, as on an ID card.
_MARGIN = 0.35


def key_for(identity_id: uuid.UUID | str) -> str:
    # Outside raw/, so that the camera photos' retention does not delete it.
    return f"people/{identity_id}/face.jpg"


def crop(photo: bytes, bbox: list[float]) -> bytes | None:
    """A square JPEG of the face, at most ``SIDE`` pixels; None if the photo cannot be read."""
    image = cv2.imdecode(np.frombuffer(photo, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        return None
    height, width = image.shape[:2]
    x1, y1, x2, y2 = bbox
    side = max(x2 - x1, y2 - y1) * (1 + 2 * _MARGIN)
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    left, top = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
    right, bottom = int(min(width, cx + side / 2)), int(min(height, cy + side / 2))
    if right - left < 2 or bottom - top < 2:
        return None
    face = image[top:bottom, left:right]
    scale = min(1.0, SIDE / max(face.shape[:2]))
    if scale < 1:
        face = cv2.resize(face, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    ok, encoded = cv2.imencode(".jpg", face, [cv2.IMWRITE_JPEG_QUALITY, 88])
    return encoded.tobytes() if ok else None


def keep(s3: Any, settings: AppSettings, identity_id: uuid.UUID | str, photo: bytes, bbox: list[float]) -> None:
    """Keep this face as the person's photo, unless they have one. Never fails a registration."""
    try:
        with session_scope() as session:
            identity = session.get(Identity, uuid.UUID(str(identity_id)))
            if identity is None or identity.primary_s3_key:
                return
            small = crop(photo, bbox)
            if small is None:
                return
            key = key_for(identity.id)
            s3.put_object(Bucket=settings.s3_bucket_raw, Key=key, Body=small, ContentType="image/jpeg")
            identity.primary_s3_key = key
    except Exception:  # noqa: BLE001 - the person is registered either way
        logger.warning("the face photo of a person could not be kept", extra={"identity_id": str(identity_id)},
                       exc_info=True)


def delete(s3: Any, settings: AppSettings, key: str | None) -> None:
    """Delete a person's face photo; one that is gone already counts as deleted."""
    if not key:
        return
    try:
        s3.delete_object(Bucket=settings.s3_bucket_raw, Key=key)
    except (BotoCoreError, ClientError):
        logger.warning("a face photo could not be deleted", extra={"s3_key": key}, exc_info=True)
        raise
