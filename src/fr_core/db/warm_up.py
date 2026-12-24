"""Reading into the database's memory what the cameras' photos need, when a worker starts.

After the database starts, or after something else filled its memory, each photo waited for the disk:
in the load test with a million visits, cameras were 13 s late for the first two minutes, against 0.4 s
once the data was in memory. What a photo needs most is small: the registered faces with their index,
to name people, and the indexes that each new visit is added to, whose places are random (ids). Those
are read with ``pg_prewarm`` (migration 0012), while the worker loads its face model: on the load test's
computer, 0.4 GB in a few seconds.

The database itself also keeps the list of what it had in memory and reads it again when it starts
(``pg_prewarm.autoprewarm``, set in the Compose files): that covers what is not listed here.

Never in the way: without the extension, or if anything fails, the worker starts as before.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from sqlalchemy import text

logger = logging.getLogger("fr_core.db.warm_up")

# What naming people reads for each face: into the database's own memory (``buffer``). The registered
# faces' numbers are kept apart from their rows (TOAST), so that table is read too.
NAMING = ("identities", "pk_identities", "identity_embeddings", "ix_identity_embeddings_embedding_hnsw",
          "ix_identity_embeddings_identity_id_model_name")
# The indexes each new visit, face and notification is added to, at random places: about 40 MB each with a
# million visits, too much for the database's memory beside everything else, so only into the computer's
# file cache (``read``), from where the database takes them without waiting for the disk.
SAVING = ("pk_events", "uq_events_request_id", "pk_event_faces", "ix_event_faces_event_id", "event_face_bits_pkey",
          "event_summary_pkey", "pk_event_people", "pk_notifications", "ix_notifications_event_id_status",
          "ix_audit_log_request_id_stage")
RELATIONS = tuple((name, "buffer") for name in NAMING) + tuple((name, "read") for name in SAVING)


def warm_up(session_scope: Any, relations: tuple[tuple[str, str], ...] = RELATIONS) -> dict[str, Any]:
    """Read ``relations`` (name, pg_prewarm mode) into memory; returns what was read. Problems are only logged."""
    started = time.monotonic()
    pages = 0
    try:
        with session_scope() as session:
            if not session.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'pg_prewarm'")):
                logger.info("database not warmed up: the extension pg_prewarm is not installed")
                return {"warmed": False}
            for name, mode in relations:
                found = session.execute(
                    text("SELECT c.oid, c.reltoastrelid FROM pg_class c WHERE c.oid = to_regclass(:name)"), {"name": name}
                ).first()
                if found is None:
                    continue  # not in this version of the schema
                for oid in (found.oid, found.reltoastrelid):
                    if oid:
                        pages += session.scalar(text("SELECT pg_prewarm(CAST(:oid AS oid)::regclass, :mode)"),
                                                {"oid": oid, "mode": mode}) or 0
    except Exception as exc:  # noqa: BLE001 - only makes the first photos faster
        logger.warning("could not warm up the database (%s); going on without", type(exc).__name__)
        return {"warmed": False}
    seconds = round(time.monotonic() - started, 2)
    megabytes = round(pages * 8192 / 1e6)
    logger.info("database warmed up", extra={"warm_up_pages": pages, "warm_up_mb": megabytes, "warm_up_seconds": seconds})
    return {"warmed": True, "pages": pages, "mb": megabytes, "seconds": seconds}
