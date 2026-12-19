from __future__ import annotations

import time
import uuid

import pytest
import redis
from confluent_kafka.admin import AdminClient, NewTopic

from fr_core.settings import get_settings
from fr_ingest.deps import reset_cached_clients_for_tests


@pytest.fixture(autouse=True)
def leave_photo_expiry_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Workers started by tests must not change how long the developer's own photos are kept."""
    monkeypatch.setattr("fr_worker.worker.apply_frame_retention", lambda *_args: None)


@pytest.fixture
def stack(monkeypatch: pytest.MonkeyPatch):
    """Private topics and Redis database, so a worker running on this machine is not involved."""
    suffix = uuid.uuid4().hex[:8]
    topics = [f"pytest.in.{suffix}", f"pytest.failed.{suffix}"]
    redis_server = get_settings().redis_url.rsplit("/", 1)[0]
    # Take a database of our own, so test runs side by side do not clear each other's state.
    redis_url = next(
        url
        for url in (f"{redis_server}/{n}" for n in range(15, 7, -1))
        if redis.from_url(url).set("pytest-in-use", "1", nx=True, ex=600)
    )
    monkeypatch.setenv("KAFKA_TOPIC_FRAMES_INCOMING", topics[0])
    monkeypatch.setenv("KAFKA_TOPIC_FRAMES_FAILED", topics[1])
    monkeypatch.setenv("REDIS_URL", redis_url)
    monkeypatch.setenv("VISIT_IDLE_TIMEOUT_SECONDS", "2")
    monkeypatch.setenv("METRICS_ENABLED", "false")
    reset_cached_clients_for_tests()
    settings = get_settings()
    admin = AdminClient({"bootstrap.servers": settings.kafka_brokers})
    for future in admin.create_topics([NewTopic(t, 1, 1) for t in topics]).values():
        future.result(45)  # slow when the machine is busy
    deadline = time.monotonic() + 45
    while any(p.leader < 0 for t in topics for p in admin.list_topics(t, timeout=45).topics[t].partitions.values()):
        assert time.monotonic() < deadline, "the new topics never became ready"
        time.sleep(0.1)
    yield suffix, settings
    redis.from_url(redis_url).flushdb()
    for future in admin.delete_topics(topics).values():
        future.result(45)  # slow when the machine is busy
    reset_cached_clients_for_tests()
