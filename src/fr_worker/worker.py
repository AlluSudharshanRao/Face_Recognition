from __future__ import annotations

import json
import logging
import os
import time
import uuid
from typing import Any

from confluent_kafka import Consumer, KafkaException, Message, Producer

from fr_core.db.models import AuditStatus
from fr_core.embeddings import get_embedder, search_best_match
from fr_core.embeddings.embedder import Embedder, FaceEmbedding, FaceNotFoundError
from fr_core.embeddings.match import MatchResult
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
from fr_core.voting.engine import TemporalVoter, VoteDecision, VoteResult
from fr_core.voting.factory import build_voter
from fr_worker import db
from fr_worker.deps import build_consumer, build_producer, get_app_settings, get_s3_client
from fr_worker.errors import describe_error, is_retryable
from fr_worker.events import persist_committed_event, persist_visit_event
from fr_ingest.logging_setup import configure_logging
from fr_core.observability.metrics import (
    record_worker_error,
    record_worker_event_committed,
    record_worker_processed,
    record_worker_skipped,
    start_worker_metrics_server,
)

logger = logging.getLogger("fr_worker")

STAGE_FETCH = "stage4.worker"
STAGE_MATCH = "stage5.match"
STAGE_VOTING = "stage6.voting"
STAGE_NOTIFY = "stage7.notify"
STAGE_FAILED = "worker.failed"

VISIT_SWEEP_INTERVAL_S = 5.0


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


def _match_from_audit(detail: dict[str, Any]) -> MatchResult | None:
    """Rebuild a MatchResult from a prior stage5.match audit (or raise FaceNotFoundError)."""
    if detail.get("no_face"):
        raise FaceNotFoundError(str(detail.get("reason") or "no face detected"))
    if not detail.get("matched"):
        return None
    return MatchResult(
        identity_id=uuid.UUID(str(detail["identity_id"])),
        display_name=str(detail.get("display_name") or ""),
        similarity=float(detail.get("similarity") or 0.0),
    )


def _faces_from_match_detail(detail: dict[str, Any]) -> list[dict[str, Any]]:
    """Face rows for visit aggregation (from Phase 1 audit or legacy single-face detail)."""
    faces = detail.get("faces")
    if isinstance(faces, list):
        return list(faces)
    if detail.get("no_face"):
        return []
    if detail.get("matched"):
        return [
            {
                "bbox": [],
                "quality": 1.0,
                "matched": True,
                "identity_id": detail.get("identity_id"),
                "display_name": detail.get("display_name"),
                "similarity": detail.get("similarity"),
            }
        ]
    return [{"bbox": [], "quality": 1.0, "matched": False}]


def _faces_for_visit(
    detail: dict[str, Any],
    embeddings: list[FaceEmbedding] | None = None,
) -> list[dict[str, Any]]:
    """Attach embeddings (when available) for within-visit tracking."""
    rows = _faces_from_match_detail(detail)
    if not embeddings:
        return rows
    out: list[dict[str, Any]] = []
    for i, row in enumerate(rows):
        item = dict(row)
        if i < len(embeddings):
            item["embedding"] = list(embeddings[i].embedding)
            if not item.get("bbox"):
                item["bbox"] = list(embeddings[i].bbox)
            if item.get("quality") is None:
                item["quality"] = float(embeddings[i].quality)
        out.append(item)
    return out


def _has_visit(incoming: FrameIncomingMessage) -> bool:
    return bool(incoming.visit_id and str(incoming.visit_id).strip())


def _write_no_face_match(
    session: Any,
    incoming: FrameIncomingMessage,
    *,
    model_name: str,
    reason: str,
) -> None:
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.SUCCEEDED,
        message="no face detected",
        detail_json={
            "s3_key": incoming.s3_key,
            "matched": False,
            "no_face": True,
            "face_count": 0,
            "faces": [],
            "model_name": model_name,
            "reason": reason,
        },
    )


def _face_audit_entry(face: FaceEmbedding, match: MatchResult | None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "bbox": list(face.bbox),
        "quality": float(face.quality),
        "matched": match is not None,
    }
    if match is not None:
        entry["identity_id"] = str(match.identity_id)
        entry["display_name"] = match.display_name
        entry["similarity"] = match.similarity
    return entry


def _persist_match_from_faces(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    faces: list[FaceEmbedding],
    model_name: str,
) -> MatchResult | None:
    """Search pgvector for each face; audit lists all; return primary (largest) match."""
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.STARTED,
        message="embedding search started",
        detail_json={"s3_key": incoming.s3_key, "face_count": len(faces)},
    )

    face_entries: list[dict[str, Any]] = []
    primary_match: MatchResult | None = None
    for i, face in enumerate(faces):
        match = search_best_match(
            session,
            face.embedding,
            model_name=model_name,
            min_similarity=settings.match_min_similarity,
        )
        face_entries.append(_face_audit_entry(face, match))
        if i == 0:
            primary_match = match

    detail: dict[str, Any] = {
        "s3_key": incoming.s3_key,
        "matched": primary_match is not None,
        "model_name": model_name,
        "min_similarity": settings.match_min_similarity,
        "face_count": len(faces),
        "faces": face_entries,
    }
    if primary_match is not None:
        detail["identity_id"] = str(primary_match.identity_id)
        detail["display_name"] = primary_match.display_name
        detail["similarity"] = primary_match.similarity
        message = "matched known identity"
        if len(faces) > 1:
            message = f"matched primary of {len(faces)} faces"
    else:
        message = "no match above threshold (unknown)"
        if len(faces) > 1:
            message = f"no primary match among {len(faces)} faces"

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.SUCCEEDED,
        message=message,
        detail_json=detail,
    )
    return primary_match


def _dispatch_notification(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    event_id: Any,
    dispatcher: NotificationDispatcher | None = None,
) -> None:
    """Persist and dispatch one notification per new event (log stub locally)."""
    if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_NOTIFY):
        db.write_audit(
            session,
            request_id=incoming.request_id,
            stage=STAGE_NOTIFY,
            status=AuditStatus.SKIPPED,
            message="already succeeded; skipping",
            detail_json={"event_id": str(event_id)},
        )
        return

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
        ttl_seconds=settings.visit_redis_ttl_seconds,
        iou_threshold=settings.visit_track_iou_threshold,
        emb_threshold=settings.visit_track_emb_threshold,
        idle_seconds=settings.visit_idle_timeout_seconds,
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
    match: MatchResult | None,
    voter: TemporalVoter,
    dispatcher: NotificationDispatcher | None = None,
) -> VoteDecision:
    """Record a vote and persist consensus before applying its Redis cooldown."""
    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.STARTED,
        message="temporal voting started",
        detail_json={"s3_key": incoming.s3_key},
    )

    decision = voter.record(
        device_id=incoming.device_id,
        camera_name=incoming.camera_name,
        request_id=incoming.request_id,
        timestamp_ms=incoming.timestamp_ms,
        identity_id=match.identity_id if match else None,
        similarity=match.similarity if match else None,
        defer_finalize=True,
        source=incoming,
    )

    detail: dict[str, Any] = {
        "s3_key": incoming.s3_key,
        "vote_result": decision.result.value,
        "vote_count": decision.vote_count,
    }

    if decision.result in (VoteResult.COMMIT_MATCH, VoteResult.COMMIT_UNKNOWN):
        event_id, created = persist_committed_event(session, incoming, decision=decision)
        detail["event_id"] = str(event_id)
        detail["identity_id"] = str(decision.identity_id) if decision.identity_id else None
        detail["event_created"] = created
        detail["finalize_vote"] = True
        message = f"consensus reached; event recorded ({decision.result.value})"
        # Always attempt notify: created=False can still mean notification was never written
        # (race / crash between event insert and notify). Persist is idempotent on event_id.
        _dispatch_notification(
            incoming, settings=settings, session=session, event_id=event_id, dispatcher=dispatcher,
        )
    elif decision.result == VoteResult.COOLDOWN:
        message = "consensus reached but suppressed by cooldown"
        if decision.identity_id:
            detail["identity_id"] = str(decision.identity_id)
    else:
        message = "vote recorded; consensus not yet reached"

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_VOTING,
        status=AuditStatus.SUCCEEDED,
        message=message,
        detail_json=detail,
    )
    return decision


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
) -> None:
    """Fetch object from S3, embed, match, vote, and notify on committed events.

    InsightFace embedding runs **outside** the DB session so connections are not
    held during CPU-heavy work. When ``visit_id`` is set, skip per-frame voting and
    aggregate faces until ``visit_end`` (or max frames), then notify once.
    """
    embedder = embedder or get_embedder(settings)
    voter = voter or build_voter(settings)
    visit_store = visit_store or build_visit_store(settings)
    is_visit = _has_visit(incoming)
    commit_result = None
    identity_id = None
    committed_now = False
    pending_body: bytes | None = None
    closed_visit: VisitAggregate | None = None

    with db.session_scope() as session:
        if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_VOTING):
            detail = db.successful_audit_detail(session, request_id=incoming.request_id, stage=STAGE_VOTING)
            if detail.get("finalize_vote") or detail.get("finalize_visit"):
                commit_result = detail.get("vote_result")
                identity_id = uuid.UUID(detail["identity_id"]) if detail.get("identity_id") else None
                event_id_raw = detail.get("event_id")
                notify_incoming = incoming
                if detail.get("finalize_visit") and incoming.visit_id:
                    event_request_id = detail.get("event_request_id") or visit_event_request_id(
                        str(incoming.visit_id)
                    )
                    notify_incoming = incoming.model_copy(update={"request_id": event_request_id})
                    # A crash right after the commit can leave the visit open in Redis.
                    agg = visit_store.load(incoming.device_id, str(incoming.visit_id))
                    if agg and not agg.finalized and incoming.request_id in agg.request_ids:
                        closed_visit = agg
                if event_id_raw and not db.already_succeeded(
                    session, request_id=notify_incoming.request_id, stage=STAGE_NOTIFY,
                ):
                    _dispatch_notification(
                        notify_incoming,
                        settings=settings,
                        session=session,
                        event_id=uuid.UUID(str(event_id_raw)),
                        dispatcher=dispatcher,
                    )
        else:
            body = _fetch_frame_body(incoming, settings=settings, s3=s3, session=session)
            if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_MATCH):
                detail = db.successful_audit_detail(
                    session, request_id=incoming.request_id, stage=STAGE_MATCH,
                )
                if is_visit:
                    visit_detail, closed_visit = _apply_visit_aggregation(
                        incoming,
                        settings=settings,
                        session=session,
                        faces=_faces_for_visit(detail),
                        visit_store=visit_store,
                        dispatcher=dispatcher,
                        partition=partition,
                    )
                    if visit_detail.get("finalize_visit"):
                        committed_now = True
                        commit_result = visit_detail.get("vote_result")
                        if visit_detail.get("identity_id"):
                            identity_id = uuid.UUID(str(visit_detail["identity_id"]))
                else:
                    try:
                        match = _match_from_audit(detail)
                    except FaceNotFoundError:
                        db.write_audit(
                            session, request_id=incoming.request_id, stage=STAGE_VOTING,
                            status=AuditStatus.SUCCEEDED, message="no usable face; no vote recorded",
                            detail_json={"vote_result": "no_face"},
                        )
                        return
                    decision = _apply_temporal_voting(
                        incoming, settings=settings, session=session, match=match, voter=voter, dispatcher=dispatcher,
                    )
                    if decision.result in (VoteResult.COMMIT_MATCH, VoteResult.COMMIT_UNKNOWN):
                        committed_now = True
                        commit_result = decision.result.value
                        identity_id = decision.identity_id
            else:
                pending_body = body

    if pending_body is not None:
        model_name = embedder.model_name
        try:
            faces = embedder.embed_all(
                pending_body,
                max_faces=settings.embed_max_faces_per_frame,
            )
        except FaceNotFoundError as exc:
            with db.session_scope() as session:
                _write_no_face_match(session, incoming, model_name=model_name, reason=str(exc))
                if is_visit:
                    visit_detail, closed_visit = _apply_visit_aggregation(
                        incoming,
                        settings=settings,
                        session=session,
                        faces=[],
                        visit_store=visit_store,
                        dispatcher=dispatcher,
                        partition=partition,
                    )
                    if visit_detail.get("finalize_visit"):
                        committed_now = True
                        commit_result = visit_detail.get("vote_result")
                        if visit_detail.get("identity_id"):
                            identity_id = uuid.UUID(str(visit_detail["identity_id"]))
                else:
                    db.write_audit(
                        session, request_id=incoming.request_id, stage=STAGE_VOTING,
                        status=AuditStatus.SUCCEEDED, message="no usable face; no vote recorded",
                        detail_json={"vote_result": "no_face"},
                    )
            if closed_visit is not None:
                mark_finalized(visit_store, closed_visit, ttl_seconds=settings.visit_redis_ttl_seconds)
            if commit_result is not None and committed_now:
                record_worker_event_committed(str(commit_result), settings)
            return

        with db.session_scope() as session:
            match = _persist_match_from_faces(
                incoming, settings=settings, session=session, faces=faces, model_name=model_name,
            )
            if is_visit:
                match_detail = db.successful_audit_detail(
                    session, request_id=incoming.request_id, stage=STAGE_MATCH,
                )
                visit_detail, closed_visit = _apply_visit_aggregation(
                    incoming,
                    settings=settings,
                    session=session,
                    faces=_faces_for_visit(match_detail, faces),
                    visit_store=visit_store,
                    dispatcher=dispatcher,
                    partition=partition,
                )
                if visit_detail.get("finalize_visit"):
                    committed_now = True
                    commit_result = visit_detail.get("vote_result")
                    if visit_detail.get("identity_id"):
                        identity_id = uuid.UUID(str(visit_detail["identity_id"]))
            else:
                decision = _apply_temporal_voting(
                    incoming, settings=settings, session=session, match=match, voter=voter, dispatcher=dispatcher,
                )
                if decision.result in (VoteResult.COMMIT_MATCH, VoteResult.COMMIT_UNKNOWN):
                    committed_now = True
                    commit_result = decision.result.value
                    identity_id = decision.identity_id

    if closed_visit is not None:
        mark_finalized(visit_store, closed_visit, ttl_seconds=settings.visit_redis_ttl_seconds)
    if commit_result is not None and not is_visit:
        if committed_now:
            record_worker_event_committed(commit_result, settings)
        voter.finalize(incoming.device_id, incoming.camera_name, incoming.request_id, identity_id)
    elif commit_result is not None and is_visit and committed_now:
        record_worker_event_committed(str(commit_result), settings)


def _process_with_retry(incoming: FrameIncomingMessage, *, settings: AppSettings, **deps: Any) -> None:
    """Process one frame, waiting out short outages instead of failing the frame."""
    give_up_at = time.monotonic() + settings.worker_retry_seconds
    delay = 1.0
    while True:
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
            time.sleep(delay)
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
                detail_json={"error": error},
            )
    except Exception:
        logger.warning("could not record the failed frame in audit_log", exc_info=True)


def _caught_up_partitions(consumer: Consumer) -> set[int]:
    """Assigned partitions with no unread messages."""
    caught_up: set[int] = set()
    for tp in consumer.position(consumer.assignment()):
        low, high = consumer.get_watermark_offsets(tp, timeout=5)
        offset = tp.offset
        if offset < 0:  # nothing read since assignment: resume point is the committed offset
            offset = consumer.committed([tp], timeout=5)[0].offset
        if (offset if offset >= 0 else low) >= high:
            caught_up.add(tp.partition)
    return caught_up


def _sweep_idle_visits(
    consumer: Consumer, *, settings: AppSettings, visit_store: VisitStore, dispatcher: NotificationDispatcher,
) -> None:
    try:
        partitions = _caught_up_partitions(consumer)
        if partitions:
            finalize_idle_visits(
                settings=settings, visit_store=visit_store, dispatcher=dispatcher, partitions=partitions,
            )
    except Exception as exc:
        if not isinstance(exc, KafkaException) and not is_retryable(exc):
            raise
        logger.warning("could not close idle visits (%s); will retry", describe_error(exc))


def run(
    *,
    max_messages: int | None = None,
    group_id: str | None = None,
    auto_offset_reset: str | None = None,
    idle_timeout_s: float | None = None,
    request_id_filter: str | None = None,
) -> int:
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
    consumer = build_consumer(settings, group_id=group_id, auto_offset_reset=auto_offset_reset)
    consumer.subscribe([settings.kafka_topic_frames_incoming])
    s3 = get_s3_client(settings)
    embedder = get_embedder(settings)
    voter = build_voter(settings)
    visit_store = build_visit_store(settings)
    dispatcher = build_dispatcher(settings)
    producer = build_producer(settings)

    processed = 0
    next_sweep = time.monotonic() + VISIT_SWEEP_INTERVAL_S
    deadline = time.time() + idle_timeout_s if idle_timeout_s is not None else None

    try:
        while True:
            # A filtered run looks for one frame only; it must not act on other devices' visits.
            if request_id_filter is None and time.monotonic() >= next_sweep:
                _sweep_idle_visits(
                    consumer, settings=settings, visit_store=visit_store, dispatcher=dispatcher,
                )
                next_sweep = time.monotonic() + VISIT_SWEEP_INTERVAL_S

            msg = consumer.poll(1.0)
            if msg is None:
                if deadline is not None and time.time() > deadline:
                    return processed
                if max_messages is not None and processed >= max_messages:
                    return processed
                continue

            if msg.error():
                raise KafkaException(msg.error())

            try:
                payload = json.loads(msg.value())
                incoming = FrameIncomingMessage.model_validate(payload)
            except (ValueError, TypeError):
                logger.warning("skipping malformed kafka message")
                record_worker_skipped(settings)
                consumer.commit(message=msg, asynchronous=False)
                continue

            if request_id_filter and incoming.request_id != request_id_filter:
                record_worker_skipped(settings)
                consumer.commit(message=msg, asynchronous=False)
                continue

            try:
                _process_with_retry(
                    incoming,
                    settings=settings,
                    s3=s3,
                    embedder=embedder,
                    voter=voter,
                    visit_store=visit_store,
                    dispatcher=dispatcher,
                    partition=msg.partition(),
                )
            except Exception as exc:
                if is_retryable(exc):
                    raise  # the offset is not committed, so the frame is read again on restart
                logger.exception(
                    "frame cannot be processed; setting it aside",
                    extra={"request_id": incoming.request_id, "device_id": incoming.device_id},
                )
                _set_aside(msg, incoming, exc, settings=settings, producer=producer)
                record_worker_skipped(settings)
                consumer.commit(message=msg, asynchronous=False)
                continue
            consumer.commit(message=msg, asynchronous=False)
            record_worker_processed(incoming.device_id, settings)
            processed += 1
            logger.info(
                "processed message",
                extra={"request_id": incoming.request_id, "device_id": incoming.device_id},
            )
            if max_messages is not None and processed >= max_messages:
                return processed
    finally:
        consumer.close()
