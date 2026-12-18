"""Automatic deletion of old camera photos, done by the object store itself."""

from __future__ import annotations

import logging
from typing import Any

from botocore.exceptions import ClientError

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
