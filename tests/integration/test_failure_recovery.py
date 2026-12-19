"""Worker recovery against the real Kafka, Postgres, Redis and object store."""

from __future__ import annotations

import io
import os
import signal
import subprocess
import sys
import time

import pytest
from confluent_kafka import Consumer
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from fr_core.schemas import FrameIncomingMessage
from fr_ingest.app import create_app
from fr_worker.deps import build_producer
from fr_worker.worker import run as run_worker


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


def _start_worker(group: str, setup: str = "") -> subprocess.Popen:
    """Like python -m fr_worker, but without touching the expiry of real photos."""
    program = (
        "import fr_worker.worker as w; w.apply_frame_retention = lambda *_: None\n"
        f"{setup}\nfrom fr_worker.__main__ import main; main()"
    )
    return subprocess.Popen([sys.executable, "-c", program], env={**os.environ, "WORKER_GROUP_ID": group})


def _wait_for_result(client: TestClient, request_id: str, worker: subprocess.Popen) -> str:
    deadline = time.monotonic() + 40
    while (status := client.get(f"/ingest/result/{request_id}").json()["match_status"]) == "pending":
        assert time.monotonic() < deadline and worker.poll() is None
        time.sleep(0.1)
    return status


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="Windows ends programs without a signal")
@pytest.mark.parametrize(("how", "limit"), [("SIGTERM", 12), ("SIGKILL", 22)])
def test_another_worker_soon_takes_over(stack, how: str, limit: float) -> None:
    """Kafka's default is to wait 45 seconds for a worker that left without a word."""
    suffix, _settings = stack
    group, device = f"pytest-{suffix}", f"dev-{suffix}"
    client = TestClient(create_app())
    first = _start_worker(group)
    try:
        _wait_for_result(client, _send(client, device, "before"), first)
        stopped = time.monotonic()
        number = getattr(signal, how)  # by name, because Windows has no SIGKILL
        first.send_signal(number)
        assert first.wait(10) == (0 if how == "SIGTERM" else -number)
    finally:
        first.kill()
    after = _send(client, device, "after")
    assert run_worker(max_messages=1, group_id=group, idle_timeout_s=40) == 1
    assert client.get(f"/ingest/result/{after}").json()["match_status"] == "unknown"
    assert time.monotonic() - stopped < limit


@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="Windows cannot freeze a program with a signal")
@pytest.mark.parametrize("during", ["process_incoming", "_sweep_idle_visits"])
def test_worker_goes_on_after_being_frozen(stack, tmp_path, during: str) -> None:
    """As when a laptop sleeps: the worker missed its deadlines, and lost its cameras meanwhile."""
    suffix, settings = stack
    device, started = f"dev-{suffix}", tmp_path / "started"
    client = TestClient(create_app())
    setup = f"""
import pathlib, time
from confluent_kafka import Consumer
real, started = w.{during}, pathlib.Path({str(started)!r})
def slow(*args, **kwargs):
    if not started.exists():
        started.touch()
        time.sleep(2)
    return real(*args, **kwargs)
w.{during} = slow
w.build_consumer = lambda settings, **_: Consumer({{  # limits short enough for a test
    "bootstrap.servers": settings.kafka_brokers, "group.id": "pytest-{suffix}",
    "auto.offset.reset": "earliest", "enable.auto.commit": False,
    "session.timeout.ms": 6000, "max.poll.interval.ms": 6000,
}})
"""
    worker = _start_worker(f"pytest-{suffix}", setup)
    try:
        before = _send(client, device, "before")
        deadline = time.monotonic() + 40
        while not started.exists():
            assert time.monotonic() < deadline and worker.poll() is None
            time.sleep(0.05)
        worker.send_signal(signal.SIGSTOP)
        time.sleep(10)
        worker.send_signal(signal.SIGCONT)
        for request_id in (before, _send(client, device, "after")):
            assert _wait_for_result(client, request_id, worker) == "unknown"
        worker.send_signal(signal.SIGTERM)
        assert worker.wait(15) == 0
    finally:
        worker.kill()
    with create_engine(settings.database_url).connect() as conn:
        times_matched = conn.execute(
            text("SELECT count(*) FROM audit_log WHERE request_id = :id "
                 "AND stage = 'stage5.match' AND status = 'succeeded'"), {"id": before},
        ).scalar_one()
    assert times_matched == 1
