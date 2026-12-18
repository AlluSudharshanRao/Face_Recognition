"""Read per-frame match outcome from worker audit_log (stage5.match)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

from fr_core.db.models import AuditStatus
from fr_worker.db import already_succeeded, has_audit, session_scope, successful_audit_detail

STAGE_MATCH = "stage5.match"
STAGE_FAILED = "worker.failed"


def format_match_outcome(detail: dict[str, Any]) -> dict[str, Any]:
    matched = bool(detail.get("matched"))
    no_face = bool(detail.get("no_face"))
    if no_face:
        match_status = "no_face"
    elif matched:
        match_status = "matched"
    else:
        match_status = "unknown"
    faces = detail.get("faces")
    if not isinstance(faces, list):
        faces = []
    face_count = detail.get("face_count")
    if face_count is None:
        face_count = len(faces)
    return {
        "match_status": match_status,
        "matched": matched,
        "identity_id": detail.get("identity_id"),
        "display_name": detail.get("display_name"),
        "similarity": detail.get("similarity"),
        "no_face": no_face,
        "model_name": detail.get("model_name"),
        "face_count": int(face_count),
        "unknown_count": detail.get("unknown_count"),
        "unclear_count": detail.get("unclear_count"),
        "faces": faces,
    }


def fetch_match_outcome(request_id: str) -> dict[str, Any] | None:
    """Return match fields once the worker is done with the frame; else None (still pending)."""
    with session_scope() as session:
        if not already_succeeded(session, request_id=request_id, stage=STAGE_MATCH):
            if has_audit(session, request_id=request_id, stage=STAGE_FAILED, status=AuditStatus.FAILED):
                return {"match_status": "failed", "matched": False}
            return None
        detail = successful_audit_detail(session, request_id=request_id, stage=STAGE_MATCH)
    return format_match_outcome(detail)


def wait_for_match_outcome(request_id: str, *, wait_seconds: float) -> dict[str, Any]:
    """Sync poll until match audit exists or timeout (tests / sync callers)."""
    if wait_seconds <= 0:
        return {"match_status": "pending", "matched": False}

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        outcome = fetch_match_outcome(request_id)
        if outcome is not None:
            return outcome
        time.sleep(0.25)

    return {"match_status": "timeout", "matched": False}


async def wait_for_match_outcome_async(request_id: str, *, wait_seconds: float) -> dict[str, Any]:
    """Async poll — does not block the event loop (uses asyncio.sleep)."""
    if wait_seconds <= 0:
        return {"match_status": "pending", "matched": False}

    deadline = time.monotonic() + wait_seconds
    while time.monotonic() < deadline:
        outcome = await asyncio.to_thread(fetch_match_outcome, request_id)
        if outcome is not None:
            return outcome
        await asyncio.sleep(0.25)

    return {"match_status": "timeout", "matched": False}
