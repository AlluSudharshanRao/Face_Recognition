"""Redis and in-memory voting/cooldown stores."""

from __future__ import annotations

import json
import time
import uuid
from typing import Protocol

from fr_core.schemas import FrameIncomingMessage
from fr_core.voting.types import FrameVote


class VotingStore(Protocol):
    def append_vote(self, device_id: str, camera_name: str, vote: FrameVote, *, window_size: int, ttl_seconds: int) -> None:
        ...

    def list_votes(self, device_id: str, camera_name: str) -> list[FrameVote]:
        ...

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        ...

    def finalize(
        self, device_id: str, camera_name: str, request_id: str, identity_key: str, *,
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
            "source": vote.source.model_dump(mode="json") if vote.source else None,
        }
    )


def _deserialize_vote(raw: str) -> FrameVote:
    payload = json.loads(raw)
    identity_raw = payload.get("identity_id")
    identity_id = uuid.UUID(identity_raw) if identity_raw else None
    source = payload.get("source")
    return FrameVote(
        identity_id=identity_id,
        request_id=payload["request_id"],
        ts_ms=int(payload["ts_ms"]),
        similarity=payload.get("similarity"),
        source=FrameIncomingMessage.model_validate(source) if source else None,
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

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        return bool(self._client.exists(_cooldown_key(device_id, camera_name, identity_key)))

    def finalize(
        self, device_id: str, camera_name: str, request_id: str, identity_key: str, *,
        cooldown_seconds: int,
    ) -> None:
        # Apply the cooldown once and keep any votes added after this frame.
        self._client.eval(
            """
            local votes = redis.call('LRANGE', KEYS[1], 0, -1)
            for i, raw in ipairs(votes) do
                if cjson.decode(raw).request_id == ARGV[1] then
                    redis.call('SET', KEYS[2], '1', 'EX', ARGV[2])
                    if i == 1 then
                        redis.call('DEL', KEYS[1])
                    else
                        redis.call('LTRIM', KEYS[1], 0, i - 2)
                    end
                    return
                end
            end
            """,
            2, _vote_key(device_id, camera_name), _cooldown_key(device_id, camera_name, identity_key),
            request_id, cooldown_seconds,
        )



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

    def is_on_cooldown(self, device_id: str, camera_name: str, identity_key: str) -> bool:
        key = _cooldown_key(device_id, camera_name, identity_key)
        until = self._cooldown_until.get(key)
        if until is None:
            return False
        if time.time() >= until:
            del self._cooldown_until[key]
            return False
        return True

    def finalize(
        self, device_id: str, camera_name: str, request_id: str, identity_key: str, *,
        cooldown_seconds: int,
    ) -> None:
        key = _vote_key(device_id, camera_name)
        votes = self._votes.get(key, [])
        for index, vote in enumerate(votes):
            if vote.request_id == request_id:
                del votes[index:]
                self._cooldown_until[_cooldown_key(device_id, camera_name, identity_key)] = (
                    time.time() + cooldown_seconds
                )
                break
