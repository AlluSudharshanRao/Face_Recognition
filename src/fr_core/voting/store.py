"""Redis and in-memory voting/cooldown stores."""

from __future__ import annotations

import json
import time
import uuid
from typing import Protocol

from fr_core.voting.types import FrameVote, UNKNOWN_IDENTITY_KEY


class VotingStore(Protocol):
    def append_vote(self, device_id: str, camera_name: str, vote: FrameVote, *, window_size: int, ttl_seconds: int) -> None:
        ...

    def list_votes(self, device_id: str, camera_name: str) -> list[FrameVote]:
        ...

    def clear_votes(self, device_id: str, camera_name: str) -> None:
        ...

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        ...

    def set_cooldown(
        self,
        device_id: str,
        camera_name: str,
        identity_key: str,
        *,
        cooldown_seconds: int,
    ) -> None:
        ...


def _vote_key(device_id: str, camera_name: str) -> str:
    return f"fr:vote:{device_id}:{camera_name}"


def _cooldown_key(device_id: str, camera_name: str, identity_key: str) -> str:
    return f"fr:cooldown:{device_id}:{camera_name}:{identity_key}"


def _serialize_vote(vote: FrameVote) -> str:
    return json.dumps(
        {
            "identity_id": str(vote.identity_id) if vote.identity_id else None,
            "request_id": vote.request_id,
            "ts_ms": vote.ts_ms,
            "similarity": vote.similarity,
        }
    )


def _deserialize_vote(raw: str) -> FrameVote:
    payload = json.loads(raw)
    identity_raw = payload.get("identity_id")
    identity_id = uuid.UUID(identity_raw) if identity_raw else None
    return FrameVote(
        identity_id=identity_id,
        request_id=payload["request_id"],
        ts_ms=int(payload["ts_ms"]),
        similarity=payload.get("similarity"),
    )


class RedisVotingStore:
    def __init__(self, client) -> None:
        self._client = client

    def append_vote(self, device_id: str, camera_name: str, vote: FrameVote, *, window_size: int, ttl_seconds: int) -> None:
        key = _vote_key(device_id, camera_name)
        pipe = self._client.pipeline()
        pipe.lpush(key, _serialize_vote(vote))
        pipe.ltrim(key, 0, window_size - 1)
        pipe.expire(key, ttl_seconds)
        pipe.execute()

    def list_votes(self, device_id: str, camera_name: str) -> list[FrameVote]:
        raw_items = self._client.lrange(_vote_key(device_id, camera_name), 0, -1)
        return [_deserialize_vote(item) for item in raw_items]

    def clear_votes(self, device_id: str, camera_name: str) -> None:
        self._client.delete(_vote_key(device_id, camera_name))

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        return bool(self._client.exists(_cooldown_key(device_id, camera_name, identity_key)))

    def set_cooldown(
        self,
        device_id: str,
        camera_name: str,
        identity_key: str,
        *,
        cooldown_seconds: int,
    ) -> None:
        self._client.setex(_cooldown_key(device_id, camera_name, identity_key), cooldown_seconds, "1")


class InMemoryVotingStore:
    """Test double for voting without Redis."""

    def __init__(self) -> None:
        self._votes: dict[str, list[FrameVote]] = {}
        self._cooldown_until: dict[str, float] = {}

    def append_vote(self, device_id: str, camera_name: str, vote: FrameVote, *, window_size: int, ttl_seconds: int) -> None:
        _ = ttl_seconds
        key = _vote_key(device_id, camera_name)
        items = self._votes.setdefault(key, [])
        items.insert(0, vote)
        del items[window_size:]

    def list_votes(self, device_id: str, camera_name: str) -> list[FrameVote]:
        return list(self._votes.get(_vote_key(device_id, camera_name), []))

    def clear_votes(self, device_id: str, camera_name: str) -> None:
        self._votes.pop(_vote_key(device_id, camera_name), None)

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        key = _cooldown_key(device_id, camera_name, identity_key)
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        if time.time() >= until:
            del self._cooldown_until[key]
            return False
        return True

    def set_cooldown(
        self,
        device_id: str,
        camera_name: str,
        identity_key: str,
        *,
        cooldown_seconds: int,
    ) -> None:
        self._cooldown_until[_cooldown_key(device_id, camera_name, identity_key)] = time.time() + cooldown_seconds
