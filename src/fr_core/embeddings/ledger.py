"""Who was removed, kept outside the database.

A restored backup knows nothing about removals made after it was written. This list does, so that
restoring can repeat them. It holds only identity numbers, no names.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger("fr_core.ledger")


def record_removal(path: str | None, identity_id: uuid.UUID, *, erase: bool) -> None:
    """Write one line and wait until it is on the disk. Without a path nothing is recorded."""
    if not path:
        return
    line = json.dumps({"identity_id": str(identity_id), "erase": erase, "at": datetime.now(UTC).isoformat()})
    # Starts with a line break too, in case writing the line before this one was cut short.
    descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(descriptor, f"\n{line}\n".encode())
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_removals(path: Path) -> dict[uuid.UUID, bool]:
    """Everybody who was removed, and whether their history had to be erased as well."""
    removals: dict[uuid.UUID, bool] = {}
    for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            identity_id, erase = uuid.UUID(entry["identity_id"]), bool(entry["erase"])
        except (ValueError, KeyError, TypeError):
            # Cut short while it was written: that request failed, and was not reported as done.
            logger.warning("line %d of the list of removed people is not readable", number)
            continue
        removals[identity_id] = removals.get(identity_id, False) or erase
    return removals
