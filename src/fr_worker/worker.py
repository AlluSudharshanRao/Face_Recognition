from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, cast

from botocore.exceptions import BotoCoreError, ClientError
from confluent_kafka import TIMESTAMP_NOT_AVAILABLE, Consumer, KafkaException, Message, Producer

from fr_core import camera_lag, event_faces, live_settings, retention, strangers
from fr_core.db.locks import lock_history_for_saving
from fr_core.db.warm_up import warm_up
from fr_core.db.models import AuditStatus
from fr_core.detection import ObjectDetector, Thing, get_detector, things_in
from fr_core.detection.kinds import sort_key
from fr_core.detection.voting import ThingVoter, build_thing_voter
from fr_core.embeddings import get_embedder
from fr_core.embeddings.embedder import Embedder, FaceEmbedding, FaceNotFoundError
from fr_core.embeddings.matching import match_faces
from fr_core.heartbeat import Heartbeat
from fr_core.retention import apply_frame_retention
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.notifications import build_dispatcher, persist_and_dispatch_notification
from fr_core.notifications.dispatcher import NotificationDispatcher
from fr_core.visit.aggregate import (
    VisitAggregate,
    VisitStore,
    build_visit_store,
    mark_finalized,
    primary_identity,
    record_frame_faces,
    visit_event_request_id,
)
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.factory import build_voter
from fr_core.voting.types import SeenFace, VoteDecision, VoteResult
from fr_worker import db
from fr_worker.deps import build_consumer, build_producer, get_app_settings, get_s3_client
from fr_worker.errors import describe_error, is_retryable, is_temporary_queue_error
from fr_worker.events import (
    persist_committed_event,
    persist_thing_event,
    persist_visit_event,
    thing_event_request_id,
)
from fr_ingest.logging_setup import configure_logging
from fr_core.observability.metrics import (
    record_photos_waiting,
    record_worker_error,
    record_worker_event_committed,
    record_worker_processed,
    record_worker_set_aside,
    record_worker_skipped,
    start_worker_metrics_server,
)

logger = logging.getLogger("fr_worker")

STAGE_FETCH = "stage4.worker"
STAGE_MATCH = "stage5.match"
STAGE_VOTING = "stage6.voting"
STAGE_THINGS = "stage6.things"  # things reported from a photo without a visit
STAGE_NOTIFY = "stage7.notify"
STAGE_FAILED = "worker.failed"

VISIT_SWEEP_INTERVAL_S = 5.0
_FROM_SETTINGS = object()  # process_incoming's detector: the one the settings say
# Old unknown visitors and audit rows are looked for this often (and soon after the worker starts).
STRANGER_SWEEP_INTERVAL_S = 3600.0
# They are deleted beside the cameras' photos, not between them: for this long at a time, and again after
# this while there is more. After each batch it rests as long as the batch took, at least SWEEP_PAUSE_S, so
# that the database has time for the photos; while this worker's photos wait longer than SWEEP_YIELD_S it
# deletes nothing.
SWEEP_BUDGET_S = 20.0
SWEEP_PAUSE_S = 0.2
SWEEP_AGAIN_S = 10.0
SWEEP_FIRST_S = 60.0
SWEEP_YIELD_S = 1.0


def _fetch_frame_body(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    s3: Any,
    session: Any,
) -> bytes:
    """Download frame from object storage; write stage4 audit rows."""
    if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_FETCH):
        obj = s3.get_object(Bucket=settings.s3_bucket_raw, Key=incoming.s3_key)
        return obj["Body"].read()

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_FETCH,
        status=AuditStatus.STARTED,
        message="fetch started",
        detail_json={"s3_key": incoming.s3_key},
    )
    try:
        obj = s3.get_object(Bucket=settings.s3_bucket_raw, Key=incoming.s3_key)
        body = obj["Body"].read()
        db.write_audit(
            session,
            request_id=incoming.request_id,
            stage=STAGE_FETCH,
            status=AuditStatus.SUCCEEDED,
            message="fetched frame from object store",
            detail_json={"s3_key": incoming.s3_key, "bytes": len(body)},
        )
        return body
    except Exception as e:
        db.write_audit(
            session,
            request_id=incoming.request_id,
            stage=STAGE_FETCH,
            status=AuditStatus.FAILED,
            message=f"failed: {type(e).__name__}",
            detail_json={"s3_key": incoming.s3_key},
        )
        raise


def _has_visit(incoming: FrameIncomingMessage) -> bool:
    return bool(incoming.visit_id and str(incoming.visit_id).strip())


def _write_no_face_match(
    session: Any,
    incoming: FrameIncomingMessage,
    *,
    model_name: str,
    reason: str,
    things: list[Thing] | None = None,
) -> None:
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.SUCCEEDED,
        message="no face detected",
        detail_json={
            "s3_key": incoming.s3_key,
            "device_id": incoming.device_id,
            "matched": False,
            "no_face": True,
            "face_count": 0,
            "faces": [],
            "unknown_count": 0,
            "unclear_count": 0,
            "model_name": model_name,
            "reason": reason,
            "things": [t.as_dict() for t in things or []],
        },
    )


def _write_match(
    session: Any,
    incoming: FrameIncomingMessage,
    rows: list[dict[str, Any]],
    *,
    model_name: str,
    min_similarity: float,
    things: list[Thing] | None = None,
) -> None:
    """Audit every face. The top-level match is the largest recognised face, not just the largest."""
    recognised = [row for row in rows if row["matched"]]
    detail: dict[str, Any] = {
        "s3_key": incoming.s3_key,
        "device_id": incoming.device_id,
        "matched": bool(recognised),
        "model_name": model_name,
        "min_similarity": min_similarity,
        "face_count": len(rows),
        "unknown_count": sum(1 for row in rows if not row["matched"] and row["clear"]),
        "unclear_count": sum(1 for row in rows if not row["matched"] and not row["clear"]),
        "faces": rows,
        "things": [t.as_dict() for t in things or []],
    }
    if recognised:
        detail.update({key: recognised[0][key] for key in ("identity_id", "display_name", "similarity")})
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.SUCCEEDED,
        message=f"recognised {len(recognised)} of {len(rows)} faces",
        detail_json=detail,
    )


def _dispatch_notification(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    event_id: Any,
    dispatcher: NotificationDispatcher | None = None,
) -> None:
    """Persist and dispatch one notification per new event (log stub locally)."""
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_NOTIFY,
        status=AuditStatus.STARTED,
        message="notification dispatch started",
        detail_json={"event_id": str(event_id)},
    )

    dispatcher = dispatcher or build_dispatcher(settings)
    notification_id = persist_and_dispatch_notification(
        session,
        event_id=event_id,
        settings=settings,
        dispatcher=dispatcher,
    )

    detail: dict[str, Any] = {"event_id": str(event_id)}
    if notification_id is None:
        message = "notification already exists for event"
        detail["skipped"] = True
    else:
        message = "notification dispatched"
        detail["notification_id"] = str(notification_id)
        detail["channel"] = settings.notification_channel.value

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_NOTIFY,
        status=AuditStatus.SUCCEEDED,
        message=message,
        detail_json=detail,
    )


def _apply_visit_aggregation(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    faces: list[dict[str, Any]],
    visit_store: VisitStore,
    dispatcher: NotificationDispatcher | None = None,
    partition: int | None = None,
    things: list[Thing] | None = None,
) -> tuple[dict[str, Any], VisitAggregate | None]:
    """Accumulate faces into a visit; finalize once on visit_end or max frames.

    Returns the audit detail and, when the visit was finalized, its aggregate. The caller
    must mark that aggregate finalized only after the transaction commits: otherwise a
    failed commit would leave a visit that looks finished but has no event.
    """
    visit_id = str(incoming.visit_id).strip()
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.STARTED,
        message="visit aggregation started",
        detail_json={"s3_key": incoming.s3_key, "visit_id": visit_id},
    )

    agg = record_frame_faces(
        visit_store,
        visit_id=visit_id,
        device_id=incoming.device_id,
        camera_name=incoming.camera_name,
        location=incoming.location,
        request_id=incoming.request_id,
        s3_key=incoming.s3_key,
        timestamp_ms=incoming.timestamp_ms,
        faces=faces,
        things=[t.as_dict() for t in things or []],
        ttl_seconds=settings.visit_redis_ttl_seconds,
        iou_threshold=settings.visit_track_iou_threshold,
        emb_threshold=settings.visit_track_emb_threshold,
        idle_seconds=settings.visit_idle_timeout_seconds,
        max_frames=settings.visit_max_frames,
        min_matches=settings.visit_min_matches,
        partition=partition,
    )
    closed_visit: VisitAggregate | None = None

    detail: dict[str, Any] = {
        "s3_key": incoming.s3_key,
        "visit_id": visit_id,
        "visit_end": bool(incoming.visit_end),
        "frame_count": agg.frame_count,
        "vote_result": "visit_deferred",
        "finalize_visit": False,
    }

    should_finalize = bool(incoming.visit_end) or agg.frame_count >= settings.visit_max_frames
    if agg.finalized:
        detail["vote_result"] = "visit_already_finalized"
        message = "visit already finalized; frame ignored for notify"
    elif should_finalize:
        detail.update(
            _persist_visit(incoming, settings=settings, session=session, agg=agg, dispatcher=dispatcher)
        )
        closed_visit = agg
        message = "visit finalized; one event and notify"
    else:
        message = "visit frame recorded; notify deferred"

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.SUCCEEDED,
        message=message,
        detail_json=detail,
    )
    return detail, closed_visit


def _persist_visit(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    agg: VisitAggregate,
    dispatcher: NotificationDispatcher | None,
) -> dict[str, Any]:
    """Write the visit's one event and notification; return audit detail."""
    event_id, created = persist_visit_event(session, incoming, aggregate=agg)
    if created:
        event_faces.save_for_visit(session, event_id, agg, model_name=settings.embedding_model_name)
    _dispatch_notification(
        incoming.model_copy(update={"request_id": agg.event_request_id}),
        settings=settings, session=session, event_id=event_id, dispatcher=dispatcher,
    )
    pid, _, _ = primary_identity(agg)
    return {
        "vote_result": "visit_finalized",
        "finalize_visit": True,
        "event_id": str(event_id),
        "event_request_id": agg.event_request_id,
        "event_created": created,
        "identity_id": pid,
    }


def finalize_idle_visits(
    *,
    settings: AppSettings,
    visit_store: VisitStore,
    dispatcher: NotificationDispatcher | None = None,
    partitions: set[int] | None = None,
) -> int:
    """Close visits whose device went quiet without sending visit_end; return how many.

    ``partitions`` limits this to visits whose frames this worker has fully caught up on,
    so a backlog is never mistaken for silence.
    """
    closed = 0
    for agg in visit_store.list_idle(time.time() - settings.visit_idle_timeout_seconds):
        if partitions is not None and agg.partition is not None and agg.partition not in partitions:
            continue
        last_frame = FrameIncomingMessage(
            request_id=agg.request_ids[-1],
            device_id=agg.device_id,
            camera_name=agg.camera_name,
            timestamp_ms=agg.last_ts_ms,
            s3_key=agg.s3_keys[-1] if agg.s3_keys else "",
            location=agg.location,
            visit_id=agg.visit_id,
        )
        try:
            with db.session_scope() as session:
                lock_history_for_saving(session)
                detail = _persist_visit(
                    last_frame, settings=settings, session=session, agg=agg, dispatcher=dispatcher,
                )
                db.write_audit(
                    session,
                    request_id=agg.event_request_id,
                    stage=STAGE_VOTING,
                    status=AuditStatus.SUCCEEDED,
                    message="visit went quiet; one event and notify",
                    detail_json={**detail, "visit_id": agg.visit_id, "frame_count": agg.frame_count},
                )
        except Exception as exc:
            if is_retryable(exc):
                raise  # still open, so the next sweep tries again
            record_worker_error(settings)
            logger.exception("giving up on a visit that cannot be saved")
        else:
            closed += 1
            record_worker_event_committed(detail["vote_result"], settings)
        mark_finalized(visit_store, agg, ttl_seconds=settings.visit_redis_ttl_seconds)
    return closed


def _apply_temporal_voting(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    faces: list[SeenFace],
    voter: TemporalVoter,
    dispatcher: NotificationDispatcher | None = None,
) -> list[VoteDecision]:
    """Vote for every face; save an event and notification for each person due a report.

    The caller starts the cooldowns with ``voter.finalize`` after the transaction commits.
    """
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.STARTED,
        message="temporal voting started",
        detail_json={"s3_key": incoming.s3_key},
    )

    decisions = voter.record(incoming, faces)
    events: list[dict[str, Any]] = []
    for decision in (d for d in decisions if d.commits):
        event_id, created = persist_committed_event(session, incoming, decision=decision)
        if created:
            event_faces.save_for_vote(session, event_id, decision, faces, model_name=settings.embedding_model_name)
        events.append(
            {
                "event_id": str(event_id),
                "event_created": created,
                "vote_result": decision.result.value,
                "vote_count": decision.vote_count,
                "identity_id": str(decision.identity_id) if decision.identity_id else None,
            }
        )
        # Always attempt notify: created=False can still mean the notification was never
        # written. Persist is idempotent on event_id.
        _dispatch_notification(
            incoming, settings=settings, session=session, event_id=event_id, dispatcher=dispatcher,
        )

    detail: dict[str, Any] = {"s3_key": incoming.s3_key}
    if events:
        # The first event is repeated at the top level for readers of single-person frames.
        detail.update({**events[0], "events": events, "finalize_vote": True})
        message = f"consensus reached; {len(events)} event(s) recorded"
    else:
        waiting = [d for d in decisions if d.result == VoteResult.PENDING]
        leading = max(waiting or decisions, key=lambda d: d.vote_count)
        detail["vote_result"] = leading.result.value
        detail["vote_count"] = leading.vote_count
        if leading.identity_id:
            detail["identity_id"] = str(leading.identity_id)
        message = (
            "vote recorded; consensus not yet reached" if waiting else "already reported; suppressed by cooldown"
        )
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.SUCCEEDED,
        message=message,
        detail_json=detail,
    )
    return decisions


def _thing_rows(kinds: list[str], things: list[Thing], timestamp_ms: int) -> list[dict[str, Any]]:
    """The kinds due a report, as a visit's event lists them, from this one photo."""
    rows = []
    for kind in sorted(kinds, key=sort_key):
        found = [t for t in things if t.kind == kind]
        best = max(found, key=lambda t: t.confidence)
        rows.append({
            "kind": kind, "category": best.category, "most_at_once": len(found), "frames": 1,
            "best_confidence": round(best.confidence, 3), "best_frame": 0, "best_bbox": best.as_dict()["bbox"],
            "first_ts_ms": timestamp_ms, "last_ts_ms": timestamp_ms,
        })
    return rows


def _apply_thing_voting(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    things: list[Thing],
    voter: ThingVoter,
    dispatcher: NotificationDispatcher | None = None,
) -> list[str]:
    """Report the things this camera has now seen often enough: one event and notification.

    Returns the kinds reported; the caller marks them with ``voter.finalize`` after the commit.
    """
    due = voter.record(incoming.device_id, incoming.camera_name, incoming.request_id, incoming.timestamp_ms, things)
    if not due:
        return []
    rows = _thing_rows(due, things, incoming.timestamp_ms)
    event_id, created = persist_thing_event(session, incoming, things=rows)
    _dispatch_notification(
        incoming.model_copy(update={"request_id": thing_event_request_id(incoming.request_id)}),
        settings=settings, session=session, event_id=event_id, dispatcher=dispatcher,
    )
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_THINGS,
        status=AuditStatus.SUCCEEDED,
        message=f"reported {', '.join(due)}",
        detail_json={"event_id": str(event_id), "event_created": created, "kinds": due},
    )
    return due


def _finish_saved_things(
    incoming: FrameIncomingMessage, *, settings: AppSettings, session: Any, dispatcher: NotificationDispatcher | None,
) -> list[str]:
    """The things a saved photo reported, its notification sent if it is missing; their kinds."""
    if not db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_THINGS):
        return []
    detail = db.successful_audit_detail(session, request_id=incoming.request_id, stage=STAGE_THINGS)
    if not detail.get("event_id"):
        return []
    request_id = thing_event_request_id(incoming.request_id)
    if not db.already_succeeded(session, request_id=request_id, stage=STAGE_NOTIFY):
        _dispatch_notification(
            incoming.model_copy(update={"request_id": request_id}),
            settings=settings, session=session, event_id=uuid.UUID(str(detail["event_id"])), dispatcher=dispatcher,
        )
    return list(detail.get("kinds") or [])


def _finish_saved_frame(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    visit_store: VisitStore,
    dispatcher: NotificationDispatcher | None,
) -> VisitAggregate | None:
    """A frame that was already saved came back, so the worker may have stopped right after.

    Sends any missing notification, and returns a visit that was saved but never closed.
    """
    detail = db.successful_audit_detail(session, request_id=incoming.request_id, stage=STAGE_VOTING)
    if not (detail.get("finalize_vote") or detail.get("finalize_visit")):
        return None

    notify_incoming = incoming
    closed_visit = None
    if _has_visit(incoming):
        event_request_id = detail.get("event_request_id") or visit_event_request_id(str(incoming.visit_id))
        notify_incoming = incoming.model_copy(update={"request_id": event_request_id})
        agg = visit_store.load(incoming.device_id, str(incoming.visit_id))
        if agg and not agg.finalized and incoming.request_id in agg.request_ids:
            closed_visit = agg
    if not db.already_succeeded(session, request_id=notify_incoming.request_id, stage=STAGE_NOTIFY):
        for event in detail.get("events") or [detail]:
            if event.get("event_id"):
                _dispatch_notification(
                    notify_incoming,
                    settings=settings,
                    session=session,
                    event_id=uuid.UUID(str(event["event_id"])),
                    dispatcher=dispatcher,
                )
    return closed_visit


def process_incoming(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    s3: Any,
    embedder: Embedder | None = None,
    voter: TemporalVoter | None = None,
    visit_store: VisitStore | None = None,
    dispatcher: NotificationDispatcher | None = None,
    partition: int | None = None,
    detector: ObjectDetector | None | object = _FROM_SETTINGS,
    thing_voter: ThingVoter | None = None,
) -> None:
    """Fetch object from S3, embed, match, vote, and notify on committed events.

    InsightFace embedding runs **outside** the DB session so connections are not
    held during CPU-heavy work. When ``visit_id`` is set, skip per-frame voting and
    aggregate faces until ``visit_end`` (or max frames), then notify once.

    Things and animals are looked for beside the faces (``detector``; None: not looked for). In a visit
    they are part of its event; from a camera without visits, ``thing_voter`` decides when to report them.
    """
    settings = live_settings.effective(settings, db.session_scope)  # as changed on the dashboard
    embedder = embedder or get_embedder(settings)
    voter = voter or build_voter(settings)
    visit_store = visit_store or build_visit_store(settings)
    finder = get_detector(settings) if detector is _FROM_SETTINGS else cast("ObjectDetector | None", detector)
    is_visit = _has_visit(incoming)
    votes_things = finder is not None and not is_visit
    closed_visit: VisitAggregate | None = None
    committed: list[str] = []
    reported_kinds: list[str] = []
    body: bytes | None = None

    with db.session_scope() as session:
        lock_history_for_saving(session)
        if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_VOTING):
            closed_visit = _finish_saved_frame(
                incoming, settings=settings, session=session, visit_store=visit_store, dispatcher=dispatcher,
            )
            if votes_things:
                reported_kinds = _finish_saved_things(incoming, settings=settings, session=session, dispatcher=dispatcher)
        else:
            body = _fetch_frame_body(incoming, settings=settings, s3=s3, session=session)

    if body is not None:
        no_face_reason = "no face detected"
        try:
            faces = embedder.embed_all(body, max_faces=settings.embed_max_faces_per_frame)
        except FaceNotFoundError as exc:
            faces, no_face_reason = [], str(exc)
        things = things_in(finder, body, [face.bbox for face in faces])
        if things:  # the kinds ignored on the dashboard are as if they were not there
            rules = live_settings.cached_thing_rules(db.session_scope)
            things = [thing for thing in things if not live_settings.ignored(thing, rules)]

        model_name = embedder.model_name
        with db.session_scope() as session:
            lock_history_for_saving(session)
            if faces:
                db.write_audit(
                    session,
                    request_id=incoming.request_id,
                    stage=STAGE_MATCH,
                    status=AuditStatus.STARTED,
                    message="embedding search started",
                    detail_json={"s3_key": incoming.s3_key, "face_count": len(faces)},
                )
            rows = match_faces(
                session, faces, model_name=model_name, min_similarity=settings.match_min_similarity,
            )
            if rows:
                _write_match(
                    session, incoming, rows, model_name=model_name, min_similarity=settings.match_min_similarity,
                    things=things,
                )
            else:
                _write_no_face_match(session, incoming, model_name=model_name, reason=no_face_reason, things=things)

            if is_visit:
                visit_detail, closed_visit = _apply_visit_aggregation(
                    incoming,
                    settings=settings,
                    session=session,
                    faces=[{**row, "embedding": face.embedding} for row, face in zip(rows, faces, strict=True)],
                    visit_store=visit_store,
                    dispatcher=dispatcher,
                    partition=partition,
                    things=things,
                )
                if closed_visit is not None:
                    committed.append(visit_detail["vote_result"])
            elif rows:
                decisions = _apply_temporal_voting(
                    incoming,
                    settings=settings,
                    session=session,
                    faces=[_seen_face(row, face) for row, face in zip(rows, faces, strict=True)],
                    voter=voter,
                    dispatcher=dispatcher,
                )
                committed += [d.result.value for d in decisions if d.commits]
            else:
                db.write_audit(
                    session, request_id=incoming.request_id, stage=STAGE_VOTING,
                    status=AuditStatus.SUCCEEDED, message="no usable face; no vote recorded",
                    detail_json={"vote_result": "no_face"},
                )
            if votes_things and things:  # photos without things are not counted: no need to ask Redis
                thing_voter = thing_voter or build_thing_voter(settings)
                reported_kinds = _apply_thing_voting(
                    incoming, settings=settings, session=session, things=things, voter=thing_voter,
                    dispatcher=dispatcher,
                )

    # Everything is saved now, so it is safe to stop this visit or these people reporting again.
    if closed_visit is not None:
        mark_finalized(visit_store, closed_visit, ttl_seconds=settings.visit_redis_ttl_seconds)
    if not is_visit and (committed or body is None):
        voter.finalize(incoming.device_id, incoming.camera_name, incoming.request_id)
    if reported_kinds:
        thing_voter = thing_voter or build_thing_voter(settings)
        thing_voter.finalize(incoming.device_id, incoming.camera_name, reported_kinds, incoming.timestamp_ms)
        if body is not None:
            record_worker_event_committed("things_reported", settings)
    for result in committed:
        record_worker_event_committed(result, settings)


def _seen_face(row: dict[str, Any], face: FaceEmbedding) -> SeenFace:
    return SeenFace(
        embedding=face.embedding,
        identity_id=uuid.UUID(row["identity_id"]) if row["matched"] else None,
        similarity=row.get("similarity"),
        clear=row["clear"],
        display_name=row.get("display_name"),
    )


def _process_with_retry(
    incoming: FrameIncomingMessage, *, settings: AppSettings, stop: threading.Event, heartbeat: Heartbeat,
    **deps: Any,
) -> None:
    """Process one frame, waiting out short outages instead of failing the frame."""
    give_up_at = time.monotonic() + settings.worker_retry_seconds
    delay = 1.0
    while True:
        heartbeat.beat()
        try:
            process_incoming(incoming, settings=settings, **deps)
            return
        except Exception as exc:
            record_worker_error(settings)
            if not is_retryable(exc) or time.monotonic() + delay > give_up_at:
                raise
            logger.warning(
                "dependency unavailable (%s); retrying in %.0fs", describe_error(exc), delay,
                extra={"request_id": incoming.request_id, "device_id": incoming.device_id},
            )
            if stop.wait(delay):
                raise
            delay = min(delay * 2, 15.0)


def _set_aside(
    msg: Message,
    incoming: FrameIncomingMessage,
    exc: Exception,
    *,
    settings: AppSettings,
    producer: Producer,
) -> None:
    """Copy a message that can never succeed to the failed topic, so it can be skipped safely."""
    error = describe_error(exc)
    delivery: list[Any] = []
    producer.produce(
        settings.kafka_topic_frames_failed,
        key=msg.key(),
        value=msg.value(),
        headers={"error": error.encode("utf-8")},
        on_delivery=lambda err, _msg: delivery.append(err),
    )
    producer.flush(10)
    if not delivery or delivery[0] is not None:
        # Keep the original: without a copy, skipping it would lose the frame.
        raise RuntimeError(f"could not set frame aside: {delivery[0] if delivery else 'timed out'}")

    try:
        with db.session_scope() as session:
            db.write_audit(
                session,
                request_id=incoming.request_id[:100],
                stage=STAGE_FAILED,
                status=AuditStatus.FAILED,
                message=f"set aside on {settings.kafka_topic_frames_failed}",
                detail_json={"error": error, "device_id": incoming.device_id},
            )
    except Exception:
        logger.warning("could not record the failed frame in audit_log", exc_info=True)


def _unread(consumer: Consumer) -> dict[int, int]:
    """How many messages wait in each assigned partition."""
    unread: dict[int, int] = {}
    for tp in consumer.position(consumer.assignment()):
        low, high = consumer.get_watermark_offsets(tp, timeout=5)
        offset = tp.offset
        if offset < 0:  # nothing read since assignment: resume point is the committed offset
            offset = consumer.committed([tp], timeout=5)[0].offset
        unread[tp.partition] = max(0, high - (offset if offset >= 0 else low))
    return unread


def _commit(consumer: Consumer, msg: Message) -> None:
    """Mark a message as done. If that fails, it may be read again, which repeats nothing."""
    try:
        consumer.commit(message=msg, asynchronous=False)
    except KafkaException as exc:
        if not is_temporary_queue_error(exc.args[0]):
            raise
        logger.warning("could not mark a frame as done (%s); it may be read again", exc.args[0])


def _sweep_idle_visits(
    consumer: Consumer, *, settings: AppSettings, visit_store: VisitStore, dispatcher: NotificationDispatcher,
) -> None:
    try:
        unread = _unread(consumer)
        record_photos_waiting(sum(unread.values()), settings)
        partitions = {partition for partition, count in unread.items() if count == 0}
        if partitions:
            finalize_idle_visits(
                settings=settings, visit_store=visit_store, dispatcher=dispatcher, partitions=partitions,
            )
    except Exception as exc:
        if not isinstance(exc, KafkaException) and not is_retryable(exc):
            raise
        logger.warning("could not close idle visits (%s); will retry", describe_error(exc))


def _delete_old_strangers(
    settings: AppSettings, s3: Any, *, budget_s: float = SWEEP_BUDGET_S, pause_s: float = SWEEP_PAUSE_S,
    stop: threading.Event | None = None, photos_late: Callable[[], float] = lambda: 0.0,
) -> bool:
    """Delete unknown visitors and audit rows kept longer than the settings allow, for ``budget_s`` at most.

    Returns whether more is left, to come back sooner. Problems wait for the next hour.
    """
    ends = time.monotonic() + budget_s
    stop = stop or threading.Event()
    current = live_settings.effective(settings, db.session_scope)

    def rest(batch_started: float) -> bool:
        """After a batch: whether to stop now. Waits while the photos are late, the cameras come first."""
        if stop.wait(max(pause_s, time.monotonic() - batch_started)):
            return True
        while photos_late() > SWEEP_YIELD_S:
            if time.monotonic() > ends or stop.wait(1.0):
                return True
        return time.monotonic() > ends

    try:
        while True:
            started = time.monotonic()
            with db.session_scope() as session:
                done = strangers.delete_old(session, days=current.unknown_retention_days, s3=s3, bucket=settings.s3_bucket_raw)
            if not strangers.more_left(done):
                break
            if rest(started):
                return True
        days = retention.audit_days(audit_retention_days=settings.audit_retention_days,
                                    frame_retention_days=current.frame_retention_days)
        while True:
            started = time.monotonic()
            with db.session_scope() as session:
                deleted = retention.delete_old_audit(session, days=days)
            if deleted < retention.BATCH:
                return False
            if rest(started):
                return True
    except Exception:  # noqa: BLE001 - recognising faces matters more; this is tried again
        logger.warning("could not delete old unknown visitors or audit rows; will try again", exc_info=True)
        return False


class _OldVisitorSweeper:
    """Deletes old unknown visitors and audit rows in a thread of its own, so that photos never wait for it."""

    def __init__(self, settings: AppSettings, s3: Any, stop: threading.Event, photos_late: Callable[[], float]) -> None:
        self._settings, self._s3, self._stop, self._photos_late = settings, s3, stop, photos_late
        self._thread = threading.Thread(target=self._run, name="old-visitors", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def join(self, seconds: float) -> None:
        if self._thread.is_alive():
            self._thread.join(seconds)

    def _run(self) -> None:
        wait = SWEEP_FIRST_S
        while not self._stop.wait(wait):
            more = _delete_old_strangers(self._settings, self._s3, stop=self._stop, photos_late=self._photos_late)
            wait = SWEEP_AGAIN_S if more else STRANGER_SWEEP_INTERVAL_S


def _queued_at_ms(msg: Message) -> int | None:
    """When the API put the photo in the queue, by the queue's own clock."""
    kind, ms = msg.timestamp()
    return ms if kind != TIMESTAMP_NOT_AVAILABLE and ms > 0 else None


def run(
    *,
    max_messages: int | None = None,
    group_id: str | None = None,
    auto_offset_reset: str | None = None,
    idle_timeout_s: float | None = None,
    request_id_filter: str | None = None,
    stop: threading.Event | None = None,
) -> int:
    """Process frames until ``stop`` is set (or a limit is reached); returns how many.

    The frame in progress is finished first. Closing the consumer then tells Kafka that this
    worker is gone, so that another one gets its cameras at once.
    """
    stop = stop or threading.Event()
    settings = get_app_settings()
    configure_logging(settings.log_level)
    start_worker_metrics_server(settings)

    group_id = group_id or os.getenv("WORKER_GROUP_ID") or "fr-worker"
    max_messages = max_messages if max_messages is not None else int(os.getenv("WORKER_MAX_MESSAGES", "0") or "0")
    if max_messages <= 0:
        max_messages = None

    if idle_timeout_s is None:
        idle_timeout_s = float(os.getenv("WORKER_IDLE_TIMEOUT_S", "0") or "0")
    if idle_timeout_s <= 0:
        idle_timeout_s = 30.0 if max_messages is not None else None

    auto_offset_reset = auto_offset_reset or os.getenv("WORKER_AUTO_OFFSET_RESET") or "earliest"
    s3 = get_s3_client(settings)
    try:
        apply_frame_retention(s3, live_settings.effective(settings, db.session_scope))
    except (BotoCoreError, ClientError):
        logger.warning("could not apply FRAME_RETENTION_DAYS; will try at the next start", exc_info=True)
    # While the face model loads: the database reads what the photos need into its memory.
    warming = threading.Thread(target=warm_up, args=(db.session_scope,), name="warm-up", daemon=True)
    if settings.worker_warm_up:
        warming.start()
    embedder = get_embedder(settings)
    voter = build_voter(settings)
    visit_store = build_visit_store(settings)
    dispatcher = build_dispatcher(settings)
    producer = build_producer(settings)

    processed = 0
    next_sweep = time.monotonic() + VISIT_SWEEP_INTERVAL_S
    deadline = time.time() + idle_timeout_s if idle_timeout_s is not None else None

    if warming.is_alive():
        warming.join(20)  # photos read before it is done would wait for the disk anyway; it goes on meanwhile
    # Last, because loading the model takes seconds and cameras assigned to this worker wait for it.
    consumer = build_consumer(settings, group_id=group_id, auto_offset_reset=auto_offset_reset)
    heartbeat = Heartbeat(settings)
    lateness: camera_lag.Reporter | None = None
    ended = threading.Event()
    sweeper: _OldVisitorSweeper | None = None
    try:
        lateness = camera_lag.Reporter(settings)
        # A filtered run looks for one frame only; it must not delete anything.
        if request_id_filter is None:
            sweeper = _OldVisitorSweeper(settings, s3, ended, lambda: lateness.late_seconds)
        consumer.subscribe([settings.kafka_topic_frames_incoming])
        heartbeat.start()
        if sweeper is not None:
            sweeper.start()
        while not stop.is_set():
            heartbeat.beat()
            # A filtered run looks for one frame only; it must not act on other devices' visits.
            if request_id_filter is None and time.monotonic() >= next_sweep:
                _sweep_idle_visits(
                    consumer, settings=settings, visit_store=visit_store, dispatcher=dispatcher,
                )
                next_sweep = time.monotonic() + VISIT_SWEEP_INTERVAL_S

            msg = consumer.poll(1.0)
            if msg is None:
                lateness.photo_done(None)  # nothing waiting: on time
                if deadline is not None and time.time() > deadline:
                    return processed
                if max_messages is not None and processed >= max_messages:
                    return processed
                continue

            if msg.error():
                if not is_temporary_queue_error(msg.error()):
                    raise KafkaException(msg.error())
                logger.warning("queue problem (%s); reconnecting", msg.error())
                continue

            try:
                payload = json.loads(msg.value())
                incoming = FrameIncomingMessage.model_validate(payload)
            except (ValueError, TypeError):
                logger.warning("skipping malformed kafka message")
                record_worker_skipped(settings)
                _commit(consumer, msg)
                continue

            if request_id_filter and incoming.request_id != request_id_filter:
                record_worker_skipped(settings)
                _commit(consumer, msg)
                continue

            try:
                _process_with_retry(
                    incoming,
                    settings=settings,
                    stop=stop,
                    heartbeat=heartbeat,
                    s3=s3,
                    embedder=embedder,
                    voter=voter,
                    visit_store=visit_store,
                    dispatcher=dispatcher,
                    partition=msg.partition(),
                )
            except Exception as exc:
                if is_retryable(exc) and stop.is_set():
                    break  # as below, the frame is read again
                if is_retryable(exc):
                    raise  # the offset is not committed, so the frame is read again on restart
                logger.exception(
                    "frame cannot be processed; setting it aside",
                    extra={"request_id": incoming.request_id, "device_id": incoming.device_id},
                )
                _set_aside(msg, incoming, exc, settings=settings, producer=producer)
                record_worker_set_aside(settings)
                record_worker_skipped(settings)
                _commit(consumer, msg)
                continue
            _commit(consumer, msg)
            lateness.photo_done(_queued_at_ms(msg))
            record_worker_processed(incoming.device_id, settings)
            processed += 1
            logger.info(
                "processed message",
                extra={"request_id": incoming.request_id, "device_id": incoming.device_id},
            )
            if max_messages is not None and processed >= max_messages:
                return processed
        logger.info("worker stopped")
        return processed
    finally:
        ended.set()  # the old-visitor thread stops after its batch
        heartbeat.stop()
        if lateness is not None:
            lateness.close()
        consumer.close()
        if sweeper is not None:
            sweeper.join(30)
