from __future__ import annotations

import json
import logging
import os
import time
from json import JSONDecodeError
from typing import Any

from confluent_kafka import Consumer, KafkaException

from fr_core.db.models import AuditStatus
from fr_core.embeddings import get_embedder, search_best_match
from fr_core.embeddings.embedder import Embedder, FaceNotFoundError
from fr_core.embeddings.match import MatchResult
from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import AppSettings
from fr_core.notifications import build_dispatcher, persist_and_dispatch_notification
from fr_core.notifications.dispatcher import NotificationDispatcher
from fr_core.voting.engine import TemporalVoter, VoteResult
from fr_core.voting.factory import build_voter
from fr_worker import db
from fr_worker.deps import build_consumer, get_app_settings, get_s3_client
from fr_worker.events import persist_committed_event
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


def _match_identity(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    body: bytes,
    embedder: Embedder,
) -> MatchResult | None:
    """Embed frame and search pgvector; write stage5 audit rows."""
    if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_MATCH):
        try:
            vector = embedder.embed(body)
        except FaceNotFoundError:
            return None
        return search_best_match(
            session,
            vector,
            model_name=settings.embedding_model_name,
            min_similarity=settings.match_min_similarity,
        )

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.STARTED,
        message="embedding search started",
        detail_json={"s3_key": incoming.s3_key},
    )

    try:
        vector = embedder.embed(body)
    except FaceNotFoundError as exc:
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
                "model_name": settings.embedding_model_name,
                "reason": str(exc),
            },
        )
        return None

    match = search_best_match(
        session,
        vector,
        model_name=settings.embedding_model_name,
        min_similarity=settings.match_min_similarity,
    )

    if match is None:
        db.write_audit(
            session,
            request_id=incoming.request_id,
            stage=STAGE_MATCH,
            status=AuditStatus.SUCCEEDED,
            message="no match above threshold (unknown)",
            detail_json={
                "s3_key": incoming.s3_key,
                "matched": False,
                "model_name": settings.embedding_model_name,
                "min_similarity": settings.match_min_similarity,
            },
        )
        return None

    db.write_audit(
        session,
        request_id=incoming.request_id,
        stage=STAGE_MATCH,
        status=AuditStatus.SUCCEEDED,
        message="matched known identity",
        detail_json={
            "s3_key": incoming.s3_key,
            "matched": True,
            "identity_id": str(match.identity_id),
            "display_name": match.display_name,
            "similarity": match.similarity,
            "model_name": settings.embedding_model_name,
        },
    )
    return match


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


def _apply_temporal_voting(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    session: Any,
    match: MatchResult | None,
    voter: TemporalVoter,
    dispatcher: NotificationDispatcher | None = None,
) -> None:
    """Record vote in Redis; commit events row when consensus + cooldown allow."""
    if db.already_succeeded(session, request_id=incoming.request_id, stage=STAGE_VOTING):
        db.write_audit(
            session,
            request_id=incoming.request_id,
            stage=STAGE_VOTING,
            status=AuditStatus.SKIPPED,
            message="already succeeded; skipping",
            detail_json={"s3_key": incoming.s3_key},
        )
        return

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
    )

    detail: dict[str, Any] = {
        "s3_key": incoming.s3_key,
        "vote_result": decision.result.value,
        "vote_count": decision.vote_count,
    }

    if decision.result == VoteResult.COMMIT_MATCH:
        record_worker_event_committed("commit_match", settings)
        event_id, created = persist_committed_event(session, incoming, decision=decision, match=match)
        detail["event_id"] = str(event_id)
        detail["identity_id"] = str(decision.identity_id)
        detail["event_created"] = created
        message = "consensus reached; event committed (matched)"
        if created:
            _dispatch_notification(
                incoming,
                settings=settings,
                session=session,
                event_id=event_id,
                dispatcher=dispatcher,
            )
    elif decision.result == VoteResult.COMMIT_UNKNOWN:
        record_worker_event_committed("commit_unknown", settings)
        event_id, created = persist_committed_event(session, incoming, decision=decision, match=match)
        detail["event_id"] = str(event_id)
        detail["event_created"] = created
        message = "consensus reached; event committed (unknown)"
        if created:
            _dispatch_notification(
                incoming,
                settings=settings,
                session=session,
                event_id=event_id,
                dispatcher=dispatcher,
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


def process_incoming(
    incoming: FrameIncomingMessage,
    *,
    settings: AppSettings,
    s3: Any,
    embedder: Embedder | None = None,
    voter: TemporalVoter | None = None,
    dispatcher: NotificationDispatcher | None = None,
) -> None:
    """Fetch object from S3, embed, match, vote, and notify on committed events."""
    embedder = embedder or get_embedder(settings)
    voter = voter or build_voter(settings)
    with db.session_scope() as session:
        body = _fetch_frame_body(incoming, settings=settings, s3=s3, session=session)
        match = _match_identity(
            incoming,
            settings=settings,
            session=session,
            body=body,
            embedder=embedder,
        )
        _apply_temporal_voting(
            incoming,
            settings=settings,
            session=session,
            match=match,
            voter=voter,
            dispatcher=dispatcher,
        )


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

    group_id = group_id or os.getenv("WORKER_GROUP_ID") or f"fr-worker-{int(time.time())}"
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

    processed = 0
    deadline = time.time() + idle_timeout_s if idle_timeout_s is not None else None

    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                if deadline is not None and time.time() > deadline:
                    return processed
                if max_messages is not None and processed >= max_messages:
                    return processed
                continue

            if msg.error():
                raise KafkaException(msg.error())

            raw = msg.value().decode("utf-8")
            try:
                payload = json.loads(raw)
                incoming = FrameIncomingMessage.model_validate(payload)
            except (JSONDecodeError, ValueError):
                logger.warning("skipping malformed kafka message")
                record_worker_skipped(settings)
                consumer.commit(message=msg, asynchronous=False)
                continue

            if request_id_filter and incoming.request_id != request_id_filter:
                record_worker_skipped(settings)
                consumer.commit(message=msg, asynchronous=False)
                continue

            try:
                process_incoming(incoming, settings=settings, s3=s3, embedder=embedder)
            except Exception:
                record_worker_error(settings)
                raise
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
