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


def without_person(state: dict[str, Any], identity_id: str) -> dict[str, Any]:
    def others(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [entry for entry in entries if entry.get("identity_id") != identity_id]

    cleaned = {**state, "reported": others(state.get("reported") or [])}
    cleaned["frames"] = [{**frame, "faces": others(frame["faces"])} for frame in state.get("frames") or []]
    if pending := state.get("pending"):
        cleaned["pending"] = {**pending, "people": others(pending["people"])}
    return cleaned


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

    def forget_person(self, identity_id: str) -> None:
        """Remove somebody from the state of every camera; everybody else's votes stay."""
        def apply(pipe) -> None:
            raw = pipe.get(key)
            pipe.multi()
            if raw:
                pipe.set(key, json.dumps(without_person(json.loads(raw), identity_id)), keepttl=True)

        for key in self._client.scan_iter("fr:camera:*", count=500):
            if identity_id in (self._client.get(key) or ""):
                self._client.transaction(apply, key)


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
