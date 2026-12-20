"""Postgres locks that make whole operations wait for each other until their transaction ends.

Take them before reading anything they protect. Order when both are needed: registration, history.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.orm import Session

# The numbers only have to differ from each other.
_REGISTRATION = 0x46525245
_HISTORY = 0x46525246


def lock_registration(session: Session) -> None:
    """One change to the registered people at a time."""
    session.execute(select(func.pg_advisory_xact_lock(_REGISTRATION)))


def lock_history_for_saving(session: Session) -> None:
    """For recognising somebody and saving the result. Workers do not wait for each other."""
    session.execute(select(func.pg_advisory_xact_lock_shared(_HISTORY)))


def lock_history_for_erasing(session: Session) -> None:
    """Waits for all results being saved, and keeps new ones out."""
    session.execute(select(func.pg_advisory_xact_lock(_HISTORY)))
