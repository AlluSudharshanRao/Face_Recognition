from __future__ import annotations

import io
import time

import boto3
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.settings import get_settings
from fr_ingest.app import create_app as create_ingest_app
from fr_worker.worker import run as run_worker


@pytest.mark.integration
def test_stage4_worker_writes_audit_log() -> None:
    settings = get_settings()
    ingest = TestClient(create_ingest_app())

    jpeg_bytes = b"\xff\xd8" + b"\x00" * 128 + b"\xff\xd9"
    ts = 1710000000000
    r = ingest.post(
        "/ingest/frame",
        data={"device_id": "dev-w", "camera_name": "front", "timestamp_ms": ts, "location": "lab"},
        files={"frame": ("x.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")},
    )
    assert r.status_code == 202, r.text
    request_id = r.json()["request_id"]
    s3_key = r.json()["s3_key"]

    s3 = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
    )
    _ = s3.get_object(Bucket=settings.s3_bucket_raw, Key=s3_key)

    processed = run_worker(
        max_messages=1,
        group_id=f"pytest-worker-{int(time.time() * 1000)}",
        auto_offset_reset="earliest",
        idle_timeout_s=20.0,
        request_id_filter=request_id,
    )
    assert processed == 1

    engine = create_engine(settings.database_url, future=True)
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT stage, status FROM audit_log WHERE request_id = :rid ORDER BY id ASC"),
            {"rid": request_id},
        ).fetchall()

    fetch_statuses = [r[1] for r in rows if r[0] == "stage4.worker"]
    assert "started" in fetch_statuses
    assert "succeeded" in fetch_statuses

    match_statuses = [r[1] for r in rows if r[0] == "stage5.match"]
    assert "started" in match_statuses
    assert "succeeded" in match_statuses
