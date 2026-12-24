"""A bad frame must not stop the worker, and an outage must not lose a good one."""

from __future__ import annotations

import signal
import threading
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
import redis.exceptions as redis_exc
import sqlalchemy.exc as sa_exc
from botocore.exceptions import NoCredentialsError, ClientError, EndpointConnectionError
from confluent_kafka import KafkaError, KafkaException

from fr_core.schemas import FrameIncomingMessage
from fr_worker import __main__ as worker_main
from fr_worker import worker
from fr_worker.errors import describe_error, is_retryable

OUTAGE = sa_exc.OperationalError("SELECT 1", {}, Exception("server closed the connection"))
BAD_FRAME = sa_exc.DataError("INSERT", {}, Exception("value too long"))


def _client_error(code: str) -> ClientError:
    return ClientError({"Error": {"Code": code}}, "GetObject")


@pytest.mark.unit
@pytest.mark.parametrize(
    ("exc", "expected"),
    [
        (OUTAGE, True),
        (sa_exc.ProgrammingError("SELECT", {}, Exception("no such table")), True),
        (redis_exc.ConnectionError("down"), True),
        (EndpointConnectionError(endpoint_url="http://s3"), True),
        (_client_error("AccessDenied"), True),
        (_client_error("NoSuchKey"), False),
        (BAD_FRAME, False),
        (ValueError("bad"), False),
    ],
)
def test_is_retryable(exc: Exception, expected: bool) -> None:
    assert is_retryable(exc) is expected


@pytest.mark.unit
def test_describe_error_is_storable() -> None:
    text = describe_error(ValueError("a\x00b" + "x" * 1000 + "\nsecond line"))
    assert text.startswith("ValueError: ab")
    assert "\x00" not in text and "second" not in text and len(text) <= 300


class _Message:
    def __init__(self, request_id: str) -> None:
        self.frame = FrameIncomingMessage(
            request_id=request_id, device_id="d", camera_name="c", timestamp_ms=1, s3_key="k",
        )

    def error(self) -> None:
        return None

    def key(self) -> bytes:
        return b"d"

    def timestamp(self) -> tuple[int, int]:
        return 1, 1_700_000_000_000  # when the API queued it (TIMESTAMP_CREATE_TIME)

    def value(self) -> bytes:
        return self.frame.model_dump_json().encode()

    def partition(self) -> int:
        return 0


class _QueueProblem:
    def __init__(self, code: int) -> None:
        self.code = code

    def error(self) -> KafkaError:
        return KafkaError(self.code)


class _Producer:
    def __init__(self, error: Any = None) -> None:
        self.error = error
        self.sent: list[dict[str, Any]] = []

    def produce(self, topic: str, *, on_delivery: Any, **kwargs: Any) -> None:
        self.sent.append({"topic": topic, **kwargs})
        on_delivery(self.error, None)

    def flush(self, _timeout: float) -> int:
        return 0


class _Stop(threading.Event):
    """Does not really wait between retries."""

    def wait(self, _timeout: float | None = None) -> bool:
        return self.is_set()


def _run(
    monkeypatch: pytest.MonkeyPatch, process: Any, producer: _Producer, *, retry_seconds: int = 60,
    stop: threading.Event | None = None, max_messages: int | None = 1, problem: int | None = None,
    commit_errors: tuple[int, ...] = (),
) -> tuple[list[str], Any]:
    """Run the worker over frames "first" and "second"; return (committed ids, error raised)."""
    messages: list[Any] = [_Message("first"), _Message("second")]
    if problem is not None:
        messages.insert(0, _QueueProblem(problem))
    refusals = list(commit_errors)
    committed: list[str] = []

    def commit(message: _Message, asynchronous: bool) -> None:
        if refusals:
            raise KafkaException(KafkaError(refusals.pop()))
        committed.append(message.frame.request_id)

    consumer = MagicMock()
    consumer.poll.side_effect = lambda _t: messages.pop(0) if messages else None
    consumer.commit.side_effect = commit
    settings = SimpleNamespace(
        log_level="INFO",
        metrics_enabled=False,
        kafka_topic_frames_incoming="in",
        kafka_topic_frames_failed="failed",
        worker_retry_seconds=retry_seconds,
        worker_warm_up=True,
    )

    @contextmanager
    def _scope():
        yield MagicMock()

    monkeypatch.setattr(worker, "get_app_settings", lambda: settings)
    monkeypatch.setattr(worker, "configure_logging", lambda _level: None)
    # The worker starts even if the photo expiry rule cannot be set right now.
    retention = MagicMock(side_effect=NoCredentialsError())
    monkeypatch.setattr(worker, "apply_frame_retention", retention)
    monkeypatch.setattr(worker, "build_consumer", lambda *_a, **_k: consumer)
    monkeypatch.setattr(worker, "build_producer", lambda _s: producer)
    heartbeat = MagicMock()
    monkeypatch.setattr(worker, "Heartbeat", lambda _s: heartbeat)
    lateness = MagicMock(late_seconds=0.0)
    monkeypatch.setattr(worker.camera_lag, "Reporter", lambda _s: lateness)
    monkeypatch.setattr(worker, "warm_up", lambda _scope: {"warmed": False})
    for name in ("get_s3_client", "get_embedder", "build_voter", "build_visit_store", "build_dispatcher"):
        monkeypatch.setattr(worker, name, lambda _s: MagicMock())
    monkeypatch.setattr(worker.db, "session_scope", _scope)
    monkeypatch.setattr(worker, "process_incoming", process)
    try:
        worker.run(max_messages=max_messages, idle_timeout_s=5, stop=stop or _Stop())
    except Exception as exc:
        return committed, exc
    finally:
        retention.assert_called_once()
        consumer.close.assert_called_once()  # tells Kafka to give the cameras to another worker
        heartbeat.start.assert_called_once()
        heartbeat.stop.assert_called_once()
        lateness.close.assert_called_once()
    return committed, None


@pytest.mark.unit
def test_bad_frame_is_set_aside_and_next_frame_processed(monkeypatch: pytest.MonkeyPatch) -> None:
    done: list[str] = []

    def process(incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        if incoming.request_id == "first":
            raise BAD_FRAME
        done.append(incoming.request_id)

    producer = _Producer()
    committed, error = _run(monkeypatch, process, producer)
    assert error is None
    assert done == ["second"]
    assert committed == ["first", "second"]
    assert [m["topic"] for m in producer.sent] == ["failed"]
    assert b'"first"' in producer.sent[0]["value"]


@pytest.mark.unit
def test_bad_frame_is_kept_when_it_cannot_be_set_aside(monkeypatch: pytest.MonkeyPatch) -> None:
    def process(_incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        raise BAD_FRAME

    committed, error = _run(monkeypatch, process, _Producer(error="broker down"))
    assert "could not set frame aside" in str(error)
    assert committed == []


@pytest.mark.unit
def test_short_outage_is_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[str] = []

    def process(incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        attempts.append(incoming.request_id)
        if len(attempts) < 3:
            raise OUTAGE

    producer = _Producer()
    committed, error = _run(monkeypatch, process, producer)
    assert error is None
    assert attempts == ["first"] * 3
    assert committed == ["first"]
    assert producer.sent == []


@pytest.mark.unit
def test_long_outage_exits_without_losing_the_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    def process(_incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        raise OUTAGE

    producer = _Producer()
    committed, error = _run(monkeypatch, process, producer, retry_seconds=0)
    assert error is OUTAGE
    assert committed == []
    assert producer.sent == []


@pytest.mark.unit
def test_stopping_finishes_the_frame_in_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    stop, done = _Stop(), []

    def process(incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        stop.set()
        done.append(incoming.request_id)

    committed, error = _run(monkeypatch, process, _Producer(), stop=stop, max_messages=None)
    assert (error, done, committed) == (None, ["first"], ["first"])


@pytest.mark.unit
def test_stopping_during_an_outage_does_not_wait_for_its_end(monkeypatch: pytest.MonkeyPatch) -> None:
    stop, attempts = _Stop(), []

    def process(incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        attempts.append(incoming.request_id)
        stop.set()
        raise OUTAGE

    producer = _Producer()
    committed, error = _run(monkeypatch, process, producer, stop=stop, max_messages=None)
    assert (error, attempts, committed, producer.sent) == (None, ["first"], [], [])  # read again on restart


@pytest.mark.unit
def test_stop_signal_is_passed_on_and_a_second_one_is_final(monkeypatch: pytest.MonkeyPatch) -> None:
    handlers: dict[int, Any] = {}
    monkeypatch.setattr(worker_main.signal, "signal", handlers.__setitem__)

    def run(*, stop: threading.Event) -> None:
        for number in (signal.SIGTERM, signal.SIGINT):
            stop.clear()
            handlers[number](number, None)
            assert stop.is_set()
            assert handlers[number] is signal.SIG_DFL

    monkeypatch.setattr(worker_main, "run", run)
    worker_main.main()
    assert len(handlers) == 2


@pytest.mark.unit
@pytest.mark.parametrize("code", [KafkaError._MAX_POLL_EXCEEDED, KafkaError._TRANSPORT])
def test_worker_goes_on_after_the_computer_slept(monkeypatch: pytest.MonkeyPatch, code: int) -> None:
    committed, error = _run(monkeypatch, lambda *_a, **_k: None, _Producer(), problem=code)
    assert (error, committed) == (None, ["first"])


@pytest.mark.unit
def test_worker_goes_on_when_a_finished_frame_is_no_longer_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    committed, error = _run(
        monkeypatch, lambda *_a, **_k: None, _Producer(), max_messages=2,
        commit_errors=(KafkaError.UNKNOWN_MEMBER_ID,),
    )
    assert (error, committed) == (None, ["second"])


@pytest.mark.unit
def test_lasting_queue_problems_stop_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    for problem in ({"problem": KafkaError.UNKNOWN_TOPIC_OR_PART},
                    {"commit_errors": (KafkaError.GROUP_AUTHORIZATION_FAILED,)}):
        committed, error = _run(monkeypatch, lambda *_a, **_k: None, _Producer(), **problem)
        assert isinstance(error, KafkaException)
        assert committed == []


@pytest.mark.unit
def test_photos_are_recognised_while_old_visitors_are_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    """Deleting runs in a thread of its own: before, cameras waited for each round, up to 12 s."""
    deleting, may_finish, rounds = threading.Event(), threading.Event(), []

    def slow_round(_settings: Any, _s3: Any, *, stop: threading.Event, photos_late: Any) -> bool:
        assert photos_late() == 0.0  # what the worker's own photos waited: given by its lateness reporter
        rounds.append(1)
        deleting.set()
        may_finish.wait(10)
        return False

    monkeypatch.setattr(worker, "SWEEP_FIRST_S", 0.0)
    monkeypatch.setattr(worker, "_delete_old_strangers", slow_round)
    done: list[str] = []

    def process(incoming: FrameIncomingMessage, **_kwargs: Any) -> None:
        assert deleting.wait(5), "the deleting did not start"
        assert not may_finish.is_set()
        done.append(incoming.request_id)  # while the round is still going on
        if len(done) == 2:
            may_finish.set()

    try:
        committed, error = _run(monkeypatch, process, _Producer(), max_messages=2)
    finally:
        may_finish.set()
    assert error is None and done == ["first", "second"] and committed == ["first", "second"]
    assert rounds == [1]


@pytest.mark.unit
def test_how_long_a_photo_waited_comes_from_the_queue() -> None:
    from confluent_kafka import TIMESTAMP_CREATE_TIME, TIMESTAMP_NOT_AVAILABLE

    message = MagicMock()
    message.timestamp.return_value = (TIMESTAMP_CREATE_TIME, 1_700_000_000_000)
    assert worker._queued_at_ms(message) == 1_700_000_000_000
    message.timestamp.return_value = (TIMESTAMP_NOT_AVAILABLE, -1)
    assert worker._queued_at_ms(message) is None
