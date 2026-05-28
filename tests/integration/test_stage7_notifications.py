from __future__ import annotations

import io
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.settings import AppSettings, get_settings
from fr_ingest.app import create_app as create_ingest_app
from fr_worker.db import session_scope
from fr_worker.worker import run as run_worker


def _minimal_jpeg(seed: int) -> bytes:
    return b"\xff\xd8" + bytes([seed % 256]) * 128 + b"\xff\xd9"


@pytest.mark.integration
def test_stage7_one_notification_per_committed_event(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOTE_MIN_MATCHES", "3")
    get_settings.cache_clear()

    settings = AppSettings()
    embedder = get_embedder(settings)
    suffix = uuid.uuid4().hex[:8]
    jpeg = _minimal_jpeg(30 + (int(suffix[:4], 16) % 200))
    device_id = f"dev-s7-{suffix}"
    camera = "front"

    with session_scope() as session:
        enroll_identity(
            session,
            display_name=f"pytest-s7-{suffix}",
            image_bytes=jpeg,
            embedder=embedder,
            model_name=settings.embedding_model_name,
        )

    ingest = TestClient(create_ingest_app())
    request_ids: list[str] = []
    base_ts = 1_710_000_200_000

    for i in range(3):
        resp = ingest.post(
            "/ingest/frame",
            data={
                "device_id": device_id,
                "camera_name": camera,
                "timestamp_ms": base_ts + i,
                "location": "lab",
            },
            files={"frame": (f"f{i}.jpg", io.BytesIO(jpeg), "image/jpeg")},
        )
        assert resp.status_code == 202, resp.text
        request_ids.append(resp.json()["request_id"])

    group = f"pytest-stage7-{int(time.time() * 1000)}"
    for rid in request_ids:
        assert (
            run_worker(
                max_messages=1,
                group_id=group,
                auto_offset_reset="earliest",
                idle_timeout_s=25.0,
                request_id_filter=rid,
            )
            == 1
        )

    engine = create_engine(settings.database_url, future=True)
    with engine.connect() as conn:
        event_count = conn.execute(
            text("SELECT COUNT(*) FROM events WHERE device_id = :dev"),
            {"dev": device_id},
        ).scalar_one()
        notif_count = conn.execute(
            text(
                "SELECT COUNT(*) FROM notifications n "
                "JOIN events e ON e.id = n.event_id WHERE e.device_id = :dev"
            ),
            {"dev": device_id},
        ).scalar_one()
        sent_count = conn.execute(
            text(
                "SELECT COUNT(*) FROM notifications n "
                "JOIN events e ON e.id = n.event_id "
                "WHERE e.device_id = :dev AND n.status = 'sent' AND n.channel = 'log'"
            ),
            {"dev": device_id},
        ).scalar_one()
        notify_audit = conn.execute(
            text(
                "SELECT COUNT(*) FROM audit_log "
                "WHERE request_id = :rid AND stage = 'stage7.notify' AND status = 'succeeded'"
            ),
            {"rid": request_ids[2]},
        ).scalar_one()

    assert event_count == 1
    assert notif_count == 1
    assert sent_count == 1
    assert notify_audit == 1
