"""Happy-path E2E: enroll → ingest N frames → worker → verify events/notifications."""

from __future__ import annotations

import io
import time
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.embeddings import enroll_identity, get_embedder
from fr_core.settings import AppSettings, get_settings
from fr_e2e.jpeg import minimal_jpeg
from fr_e2e.types import HappyPathResult
from fr_e2e.verify import verify_pipeline_outcome
from fr_ingest.app import create_app as create_ingest_app
from fr_worker.db import session_scope
from fr_worker.worker import run as run_worker


def run_happy_path(*, settings: AppSettings | None = None) -> HappyPathResult:
    """Run full pipeline in-process (TestClient + worker). Requires live Docker stack."""
    settings = settings or AppSettings()
    get_settings.cache_clear()

    vote_min = settings.vote_min_matches
    suffix = uuid.uuid4().hex[:8]
    device_id = f"e2e-{suffix}"
    camera = "front"
    jpeg = minimal_jpeg(50 + (int(suffix[:4], 16) % 200))
    embedder = get_embedder(settings)

    with session_scope() as session:
        identity_id = enroll_identity(
            session,
            display_name=f"e2e-{suffix}",
            image_bytes=jpeg,
            embedder=embedder,
            model_name=settings.embedding_model_name,
        )

    ingest = TestClient(create_ingest_app())
    request_ids: list[str] = []
    base_ts = 1_710_001_000_000

    for i in range(vote_min):
        resp = ingest.post(
            "/ingest/frame",
            data={
                "device_id": device_id,
                "camera_name": camera,
                "timestamp_ms": base_ts + i,
                "location": "e2e-lab",
            },
            files={"frame": (f"e{i}.jpg", io.BytesIO(jpeg), "image/jpeg")},
        )
        if resp.status_code != 202:
            return HappyPathResult(
                ok=False,
                device_id=device_id,
                identity_id=str(identity_id),
                request_ids=request_ids,
                event_request_id=None,
                message=f"ingest failed: {resp.status_code} {resp.text}",
            )
        request_ids.append(resp.json()["request_id"])

    group = f"e2e-{int(time.time() * 1000)}"
    for rid in request_ids:
        processed = run_worker(
            max_messages=1,
            group_id=group,
            auto_offset_reset="earliest",
            idle_timeout_s=30.0,
            request_id_filter=rid,
        )
        if processed != 1:
            return HappyPathResult(
                ok=False,
                device_id=device_id,
                identity_id=str(identity_id),
                request_ids=request_ids,
                event_request_id=None,
                message=f"worker did not process request_id={rid}",
            )

    consensus_rid = request_ids[-1]
    checks = verify_pipeline_outcome(
        settings,
        device_id=device_id,
        consensus_request_id=consensus_rid,
    )

    engine = create_engine(settings.database_url, future=True)
    with engine.connect() as conn:
        matched = conn.execute(
            text(
                "SELECT matched_identity_id::text FROM events "
                "WHERE device_id = :dev AND request_id = :rid "
                "LIMIT 1"
            ),
            {"dev": device_id, "rid": consensus_rid},
        ).scalar_one()
    checks["event_matched_identity"] = matched == str(identity_id)

    ok = all(checks.values())
    return HappyPathResult(
        ok=ok,
        device_id=device_id,
        identity_id=str(identity_id),
        request_ids=request_ids,
        event_request_id=consensus_rid,
        checks=checks,
        message="happy path passed" if ok else f"checks failed: {checks}",
    )
