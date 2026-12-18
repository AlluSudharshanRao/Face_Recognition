"""Redis and in-memory state for temporal voting, one JSON document per camera."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Protocol, TypeVar

T = TypeVar("T")


class VotingStore(Protocol):
    def update(
        self, device_id: str, camera_name: str, change: Callable[[dict[str, Any]], T], *, ttl_seconds: int,
    ) -> T:
        """Apply ``change`` to the camera's state atomically and return its result."""
        ...


def _camera_key(device_id: str, camera_name: str) -> str:
    # JSON keeps ("a:b", "c") and ("a", "b:c") apart.
    return f"fr:camera:{json.dumps([device_id, camera_name])}"


class RedisVotingStore:
    def __init__(self, client) -> None:
        self._client = client

    def update(
        self, device_id: str, camera_name: str, change: Callable[[dict[str, Any]], T], *, ttl_seconds: int,
    ) -> T:
        key = _camera_key(device_id, camera_name)

        def apply(pipe) -> T:
            raw = pipe.get(key)
            state = json.loads(raw) if raw else {}
            result = change(state)
            pipe.multi()
            pipe.set(key, json.dumps(state), ex=ttl_seconds)
            return result

        # Re-runs ``apply`` if another worker changed the key in between.
        return self._client.transaction(apply, key, value_from_callable=True)


class InMemoryVotingStore:
    """Test double for voting without Redis."""

    def __init__(self) -> None:
        self._states: dict[str, str] = {}

    def update(
        self, device_id: str, camera_name: str, change: Callable[[dict[str, Any]], T], *, ttl_seconds: int,
    ) -> T:
        _ = ttl_seconds
        key = _camera_key(device_id, camera_name)
        state = json.loads(self._states.get(key, "{}"))
        result = change(state)
        self._states[key] = json.dumps(state)
        return result
