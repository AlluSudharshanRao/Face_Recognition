"""Idempotent ingest handling via Redis (duplicate uploads return the same 202 body)."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from threading import Lock
from typing import ContextManager, Protocol

import redis

from fr_core.settings import AppSettings


@dataclass(frozen=True)
class IdempotentResult:
    request_id: str
    s3_key: str
    complete: bool = True
    fingerprint: str | None = None


class IdempotencyStore(Protocol):
    def lock(self, scope: str, idempotency_key: str) -> ContextManager: ...

    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None: ...

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None: ...


class RedisIdempotencyStore:
    def __init__(self, client: redis.Redis):
        self._client = client

    def lock(self, scope: str, idempotency_key: str) -> ContextManager:
        return self._client.lock(
            f"ingest:lock:{json.dumps([scope, idempotency_key])}", timeout=300, blocking=False,
        )

    def _key(self, scope: str, idempotency_key: str) -> str:
        if ":" in scope or ":" in idempotency_key:
            return f"ingest:idemp-v2:{json.dumps([scope, idempotency_key])}"
        return f"ingest:idemp:{scope}:{idempotency_key}"

    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None:
        raw = self._client.get(self._key(scope, idempotency_key))
        if raw is None:
            return None
        payload = json.loads(raw)
        return IdempotentResult(**payload)

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None:
        body = json.dumps(asdict(result))
        self._client.setex(self._key(scope, idempotency_key), ttl_seconds, body)


class InMemoryIdempotencyStore:
    """In-memory store for endpoint tests."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], IdempotentResult] = {}
        self._lock = Lock()

    def lock(self, scope: str, idempotency_key: str) -> ContextManager:
        return self._lock

    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None:
        return self._data.get((scope, idempotency_key))

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None:
        _ = ttl_seconds
        self._data[(scope, idempotency_key)] = result


def build_idempotency_store(settings: AppSettings) -> IdempotencyStore:
    client = redis.Redis.from_url(
        settings.redis_url, decode_responses=True, socket_connect_timeout=3, socket_timeout=5,
    )
    return RedisIdempotencyStore(client)
