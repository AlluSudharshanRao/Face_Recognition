"""Idempotent ingest handling via Redis (duplicate uploads return the same 202 body)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Protocol

import redis

from fr_core.settings import AppSettings


@dataclass(frozen=True)
class IdempotentResult:
    request_id: str
    s3_key: str


class IdempotencyStore(Protocol):
    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None: ...

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None: ...


class RedisIdempotencyStore:
    def __init__(self, client: redis.Redis):
        self._client = client

    def _key(self, scope: str, idempotency_key: str) -> str:
        return f"ingest:idemp:{scope}:{idempotency_key}"

    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None:
        raw = self._client.get(self._key(scope, idempotency_key))
        if raw is None:
            return None
        payload = json.loads(raw)
        return IdempotentResult(request_id=payload["request_id"], s3_key=payload["s3_key"])

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None:
        body = json.dumps({"request_id": result.request_id, "s3_key": result.s3_key})
        self._client.setex(self._key(scope, idempotency_key), ttl_seconds, body)


class InMemoryIdempotencyStore:
    """Test double; not thread-safe."""

    def __init__(self) -> None:
        self._data: dict[str, IdempotentResult] = {}

    def get(self, scope: str, idempotency_key: str) -> IdempotentResult | None:
        return self._data.get(f"{scope}:{idempotency_key}")

    def put(self, scope: str, idempotency_key: str, result: IdempotentResult, ttl_seconds: int) -> None:
        _ = ttl_seconds
        self._data[f"{scope}:{idempotency_key}"] = result


def build_idempotency_store(settings: AppSettings) -> IdempotencyStore:
    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    return RedisIdempotencyStore(client)
