"""Worker recovery against the real Kafka, Postgres, Redis and object store."""

from __future__ import annotations

import io
import time
import uuid

import pytest
import redis
from confluent_kafka import Consumer
from confluent_kafka.admin import AdminClient, NewTopic
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.schemas import FrameIncomingMessage
from fr_core.settings import get_settings
from fr_ingest.app import create_app
from fr_ingest.deps import reset_cached_clients_for_tests
from fr_worker.deps import build_producer
from fr_worker.worker import run as run_worker


@pytest.fixture
def stack(monkeypatch: pytest.MonkeyPatch):
    """Private topics and Redis database, so a worker running on this machine is not involved."""
    suffix = uuid.uuid4().hex[:8]
    topics = [f"pytest.in.{suffix}", f"pytest.failed.{suffix}"]
    redis_url = get_settings().redis_url.rsplit("/", 1)[0] + "/15"
    monkeypatch.setenv("KAFKA_TOPIC_FRAMES_INCOMING", topics[0])
    monkeypatch.setenv("KAFKA_TOPIC_FRAMES_FAILED", topics[1])
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("VISIT_IDLE_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("METRICS_ENABLED", "false")
    reset_cached_clients_for_tests()
    settings = get_settings()
    admin = AdminClient({"bootstrap.servers": settings.kafka_brokers})
    for future in admin.create_topics([NewTopic(t, 1, 1) for t in topics]).values():
        future.result(10)
    client = redis.from_url(redis_url)
    client.flushdb()
    yield suffix, settings
    client.flushdb()
    for future in admin.delete_topics(topics).values():
        future.result(10)
    reset_cached_clients_for_tests()


def _send(client: TestClient, device: str, seed: str, *, ts: int = 1_710_000_000_000, **form: str) -> str:
    response = client.post(
        "/ingest/frame",
        data={"device_id": device, "camera_name": "front", "timestamp_ms": ts, **form},
        files={"frame": ("f.jpg", io.BytesIO(b"\xff\xd8" + seed.encode() * 8 + b"\xff\xd9"), "image/jpeg")},
    )
    assert response.status_code == 202, response.text
    return response.json()["request_id"]


@pytest.mark.integration
def test_worker_skips_a_bad_frame_and_processes_the_next(stack) -> None:
    suffix, settings = stack
    client = TestClient(create_app())
    bad = FrameIncomingMessage(
        request_id=f"bad-{suffix}", device_id=f"dev-{suffix}", camera_name="front",
        timestamp_ms=1, s3_key=f"raw/missing-{suffix}.jpg",
    )
    producer = build_producer(settings)
    producer.produce(settings.kafka_topic_frames_incoming, key=b"k", value=bad.model_dump_json())
    assert producer.flush(10) == 0
    good = _send(client, f"dev-{suffix}", suffix)

    assert run_worker(max_messages=1, group_id=f"pytest-{suffix}", idle_timeout_s=30) == 1

    assert client.get(f"/ingest/result/{bad.request_id}").json()["match_status"] == "failed"
    assert client.get(f"/ingest/result/{good}").json()["match_status"] == "unknown"
    consumer = Consumer({
        "bootstrap.servers": settings.kafka_brokers, "group.id": f"pytest-f-{suffix}",
        "auto.offset.reset": "earliest",
    })
    consumer.subscribe([settings.kafka_topic_frames_failed])
    msg, deadline = None, time.time() + 20
    while msg is None and time.time() < deadline:
        msg = consumer.poll(0.5)
    consumer.close()
    assert msg is not None
    assert FrameIncomingMessage.model_validate_json(msg.value()) == bad
    assert b"NoSuchKey" in dict(msg.headers())["error"]


@pytest.mark.integration
def test_visits_without_end_and_with_reused_ids_each_get_an_event(stack) -> None:
    suffix, settings = stack
    client = TestClient(create_app())
    visit, cam_a, cam_b = f"visit-{suffix}", f"a-{suffix}", f"b-{suffix}"

    def outcome(**params: str):
        return client.get(f"/ingest/visit/{visit}", params=params)

    # Device A never sends visit_end; device B uses the same visit_id.
    first = _send(client, cam_a, "one", visit_id=visit)
    other = _send(client, cam_b, "two", visit_id=visit, visit_end="true")
    run_worker(max_messages=2, group_id=f"pytest-{suffix}", idle_timeout_s=30)
    assert outcome(device_id=cam_b).json()["request_id"] == f"visit:{other}"
    assert outcome(device_id=cam_a).json()["status"] == "pending"

    run_worker(max_messages=99, group_id=f"pytest-{suffix}", idle_timeout_s=9)  # no new frames: goes idle
    assert outcome(device_id=cam_a).json()["request_id"] == f"visit:{first}"
    assert outcome().status_code == 409

    # Device A reuses the id later: pending until it closes, then its own event.
    again = _send(client, cam_a, "three", ts=1_710_000_600_000, visit_id=visit)
    assert outcome(request_id=again).json()["status"] == "pending"
    run_worker(max_messages=1, group_id=f"pytest-{suffix}", idle_timeout_s=30)
    assert outcome(device_id=cam_a).json()["status"] == "pending"
    last = _send(client, cam_a, "four", ts=1_710_000_601_000, visit_id=visit, visit_end="true")
    run_worker(max_messages=1, group_id=f"pytest-{suffix}", idle_timeout_s=30)
    result = outcome(request_id=last).json()
    assert (result["request_id"], result["frame_count"]) == (f"visit:{again}", 2)

    with create_engine(settings.database_url).connect() as conn:
        counts = conn.execute(
            text(
                "SELECT count(DISTINCT e.id), count(n.id) FROM events e "
                "LEFT JOIN notifications n ON n.event_id = e.id WHERE e.device_id IN (:a, :b)"
            ),
            {"a": cam_a, "b": cam_b},
        ).one()
    assert tuple(counts) == (3, 3)
