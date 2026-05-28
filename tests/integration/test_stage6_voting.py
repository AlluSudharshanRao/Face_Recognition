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
def test_stage6_consensus_creates_event_and_cooldown_blocks_duplicate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VOTE_MIN_MATCHES", "3")
    monkeypatch.setenv("EVENT_COOLDOWN_SECONDS", "120")
    get_settings.cache_clear()

    settings = AppSettings()
    embedder = get_embedder(settings)
    suffix = uuid.uuid4().hex[:8]
    jpeg = _minimal_jpeg(20 + (int(suffix[:4], 16) % 200))
    device_id = f"dev-s6-{suffix}"
    camera = "front"

    with session_scope() as session:
        identity_id = enroll_identity(
            session,
            display_name=f"pytest-s6-{suffix}",
            image_bytes=jpeg,
            embedder=embedder,
            model_name=settings.embedding_model_name,
        )

    ingest = TestClient(create_ingest_app())
    request_ids: list[str] = []
    base_ts = 1_710_000_100_000

    for i in range(7):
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

    group = f"pytest-stage6-{int(time.time() * 1000)}"
    for rid in request_ids:
        processed = run_worker(
            max_messages=1,
            group_id=group,
            auto_offset_reset="earliest",
            idle_timeout_s=25.0,
            request_id_filter=rid,
        )
        assert processed == 1

    engine = create_engine(settings.database_url, future=True)
    with engine.connect() as conn:
        events = conn.execute(
            text(
                "SELECT request_id, recognition_status::text, matched_identity_id::text "
                "FROM events WHERE device_id = :dev ORDER BY created_at ASC"
            ),
            {"dev": device_id},
        ).fetchall()

        assert len(events) == 1
        assert events[0][1] == "matched"
        assert events[0][2] == str(identity_id)

        cooldown_count = 0
        for rid in request_ids[5:]:
            row = conn.execute(
                text(
                    "SELECT detail_json->>'vote_result' AS vr FROM audit_log "
                    "WHERE request_id = :rid AND stage = 'stage6.voting' "
                    "ORDER BY id DESC LIMIT 1"
                ),
                {"rid": rid},
            ).first()
            if row and row[0] == "cooldown":
                cooldown_count += 1
        assert cooldown_count >= 1
