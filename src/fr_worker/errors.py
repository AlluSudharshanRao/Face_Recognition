"""Decide whether a processing failure is an outage (retry) or a bad message (set aside)."""

from __future__ import annotations

import redis.exceptions as redis_exc
import sqlalchemy.exc as sa_exc
from botocore.exceptions import BotoCoreError, ClientError

# Failures that would hit every message, so skipping the current one would lose good frames:
# dependencies that are down, or a deployment problem such as a missing table.
_OUTAGE_ERRORS = (
    sa_exc.OperationalError,
    sa_exc.InterfaceError,
    sa_exc.ProgrammingError,
    sa_exc.TimeoutError,
    redis_exc.ConnectionError,
    redis_exc.TimeoutError,
    redis_exc.ReadOnlyError,
    redis_exc.OutOfMemoryError,
    BotoCoreError,
)
_MISSING_OBJECT_CODES = {"NoSuchKey", "404"}


def is_retryable(exc: BaseException) -> bool:
    """True when the same message could succeed later without being changed."""
    if isinstance(exc, ClientError):
        return exc.response.get("Error", {}).get("Code") not in _MISSING_OBJECT_CODES
    return isinstance(exc, _OUTAGE_ERRORS)


def describe_error(exc: BaseException) -> str:
    """One short line that is safe to store in Postgres and Kafka headers."""
    first_line = (str(exc).splitlines() or [""])[0].replace("\x00", "")
    return f"{type(exc).__name__}: {first_line}"[:300]
