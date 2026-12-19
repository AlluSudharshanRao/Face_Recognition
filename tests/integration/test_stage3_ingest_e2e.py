from __future__ import annotations

import io
import json
import time

import boto3
import pytest
from confluent_kafka import Consumer
from fastapi.testclient import TestClient

from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import get_settings
from fr_ingest.app import create_app


@pytest.mark.integration
def test_stage3_ingest_uploads_to_minio_and_publishes_kafka() -> None:
    """
    Requires:
      - docker compose stack running (Stage 1)
      - env vars set (copy .env.example -> .env) so AppSettings points at local stack
    """
    settings = get_settings()
    app = create_app()
    client = TestClient(app)

    # Use a unique consumer group to avoid interference.
    group_id = f"pytest-ingest-{int(time.time() * 1000)}"
    c = Consumer(
        {
            "bootstrap.servers": settings.kafka_brokers,
            "group.id": group_id,
            "auto.offset.reset": "earliest",
        }
    )
    c.subscribe([settings.kafka_topic_frames_incoming])

    # Ensure the consumer has joined the group / received an assignment before producing.
    for _ in range(10):
        c.poll(0.1)

    jpeg_bytes = b"\xff\xd8" + b"\x00" * 128 + b"\xff\xd9"
    ts = 1710000000000
    r = client.post(
        "/ingest/frame",
        data={"device_id": "dev-it", "camera_name": "front", "timestamp_ms": ts, "location": "lab"},
        files={"frame": ("x.jpg", io.BytesIO(jpeg_bytes), "image/jpeg")},
    )
    assert r.status_code == 202, r.text
    body = r.json()
    request_id = body["request_id"]
    s3_key = body["s3_key"]

    # Verify object exists in MinIO.
    s3 = boto3.client(
        "s3",
        endpoint_url=settings.s3_endpoint,
        aws_access_key_id=settings.s3_access_key,
        aws_secret_access_key=settings.s3_secret_key,
        region_name="us-east-1",
    )
    obj = s3.get_object(Bucket=settings.s3_bucket_raw, Key=s3_key)
    data = obj["Body"].read()
    assert data.startswith(b"\xff\xd8")

    # Verify a Kafka message arrives that matches FrameIncomingMessage.
    deadline = time.time() + 10
    msg_val = None
    try:
        while time.time() < deadline and msg_val is None:
            m = c.poll(0.5)
            if m is None:
                continue
            if m.error():
                continue
            candidate = m.value().decode("utf-8")
            if request_id in candidate:
                msg_val = candidate
    finally:
        c.close()

    assert msg_val is not None, "Did not receive Kafka message on frames.incoming"
    parsed = FrameIncomingMessage.model_validate(json.loads(msg_val))
    assert parsed.request_id == request_id
    assert parsed.s3_key == s3_key
    assert parsed.device_id == "dev-it"
    assert parsed.camera_name == "front"
    assert parsed.timestamp_ms == ts

