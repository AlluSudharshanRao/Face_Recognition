from __future__ import annotations

import io
import time
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.settings import AppSettings
from fr_ingest.app import create_app as create_ingest_app
from fr_worker.db import session_scope
from fr_worker.worker import run as run_worker


def _minimal_jpeg(seed: int) -> bytes:
    return b"\xff\xd8" + bytes([seed % 256]) * 128 + b"\xff\xd9"


@pytest.mark.integration
def test_stage5_match_known_and_reject_unknown() -> None:
    settings = AppSettings()
    embedder = get_embedder(settings)
    suffix = uuid.uuid4().hex[:8]
    known_jpeg = _minimal_jpeg(40 + (int(suffix[:2], 16) % 50))
    unknown_jpeg = _minimal_jpeg(180 + (int(suffix[2:4], 16) % 50))
    device_id = f"dev-s5-{suffix}"

    with session_scope() as session:
        identity_id = enroll_identity(
            session,
            display_name=f"pytest-known-{suffix}",
            image_bytes=known_jpeg,
            embedder=embedder,
            model_name=settings.embedding_model_name,
        )

    ingest = TestClient(create_ingest_app())
    ts = 1710000000000

    known_resp = ingest.post(
        "/ingest/frame",
        data={"device_id": device_id, "camera_name": "front", "timestamp_ms": ts, "location": "lab"},
        files={"frame": ("known.jpg", io.BytesIO(known_jpeg), "image/jpeg")},
    )
    assert known_resp.status_code == 202, known_resp.text
    known_request_id = known_resp.json()["request_id"]

    unknown_resp = ingest.post(
        "/ingest/frame",
        data={"device_id": device_id, "camera_name": "front", "timestamp_ms": ts + 1, "location": "lab"},
        files={"frame": ("unknown.jpg", io.BytesIO(unknown_jpeg), "image/jpeg")},
    )
    assert unknown_resp.status_code == 202, unknown_resp.text
    unknown_request_id = unknown_resp.json()["request_id"]

    group = f"pytest-stage5-{int(time.time() * 1000)}"
    for rid in (known_request_id, unknown_request_id):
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
        known_row = conn.execute(
            text(
                "SELECT detail_json FROM audit_log "
                "WHERE request_id = :rid AND stage = 'stage5.match' AND status = 'succeeded' "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"rid": known_request_id},
        ).one()
        unknown_row = conn.execute(
            text(
                "SELECT detail_json FROM audit_log "
                "WHERE request_id = :rid AND stage = 'stage5.match' AND status = 'succeeded' "
                "ORDER BY id DESC LIMIT 1"
            ),
            {"rid": unknown_request_id},
        ).one()

    assert known_row[0]["matched"] is True
    assert known_row[0]["identity_id"] == str(identity_id)

    assert unknown_row[0]["matched"] is False
