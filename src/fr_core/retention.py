"""Automatic deletion of old camera photos, done by the object store itself, and of old audit rows.

The audit log is the record of each camera photo's way through the app. It grows by about five rows a
photo: some 19 million a day with 20 cameras. It is also how the photos of a person are found to erase
them, so it is kept at least as long as the photos are (``FRAME_RETENTION_DAYS``). Every worker deletes
old rows about once an hour, a few seconds at a time; a lock lets one worker at a time.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from botocore.exceptions import ClientError
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from fr_core.db.models import AuditLog
from fr_core.settings import AppSettings

logger = logging.getLogger("fr_core.retention")

_RULE_ID = "fr-delete-old-frames"


def apply_frame_retention(s3: Any, settings: AppSettings) -> None:
    """Make the raw bucket delete photos after FRAME_RETENTION_DAYS (0 = keep them).

    Only our own rule is changed; other lifecycle rules of the bucket stay.
    """
    bucket, days = settings.s3_bucket_raw, settings.frame_retention_days
    current = _rules(s3, bucket)
    wanted = [rule for rule in current if rule.get("ID") != _RULE_ID]
    if days:
        wanted.append(
            {"ID": _RULE_ID, "Status": "Enabled", "Filter": {"Prefix": "raw/"}, "Expiration": {"Days": days}}
        )
    if wanted:
        s3.put_bucket_lifecycle_configuration(Bucket=bucket, LifecycleConfiguration={"Rules": wanted})
    elif current:
        s3.delete_bucket_lifecycle(Bucket=bucket)
    logger.info("photo retention applied", extra={"bucket": bucket, "days": days or "forever"})


def _rules(s3: Any, bucket: str) -> list[dict[str, Any]]:
    try:
        return s3.get_bucket_lifecycle_configuration(Bucket=bucket).get("Rules", [])
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "NoSuchLifecycleConfiguration":
            return []
        raise


# --- the audit log ---------------------------------------------------------------------------------

BATCH = 10_000
# A number of our own for pg_try_advisory_xact_lock; nothing else uses it.
_LOCK = 7_310_022


def audit_days(*, audit_retention_days: int, frame_retention_days: int) -> int:
    """How long audit rows are kept: 0 is for ever. Never shorter than the photos they lead to."""
    if audit_retention_days <= 0 or frame_retention_days <= 0:
        return 0
    return max(audit_retention_days, frame_retention_days + 1)


def delete_old_audit(session: Session, *, days: int, now: datetime | None = None) -> int:
    """Delete one batch of audit rows older than ``days`` days; call again while it returns ``BATCH``."""
    if days <= 0:
        return 0
    if not session.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": _LOCK}):
        return 0  # another worker is at it
    before = (now or datetime.now(UTC)) - timedelta(days=days)
    oldest = select(AuditLog.id).where(AuditLog.created_at < before).order_by(AuditLog.created_at).limit(BATCH)
    deleted = session.execute(delete(AuditLog).where(AuditLog.id.in_(oldest))).rowcount or 0
    if deleted:
        logger.info("old audit rows deleted", extra={"rows": deleted, "days": days})
    return deleted
