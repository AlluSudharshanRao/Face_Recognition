"""When a camera that sends single photos, not visits, has seen a thing often enough to report it.

A kind is reported once it was in ``min_frames`` photos within ``window_seconds`` (of the last
``window_size`` photos with things), and not again while it stays: only after it was not seen for
``quiet_seconds``. A dog asleep at the door all afternoon is one report. Photos without things are not
counted, so that most photos need no trip to Redis.

Like the voting for faces, ``record`` says what is due and ``finalize`` remembers it as reported, after
the event is saved: if saving fails, the next photo reports it again.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from fr_core.detection.detector import Thing
from fr_core.settings import AppSettings
from fr_core.voting.store import THINGS, RedisVotingStore, VotingStore


class ThingVoter:
    def __init__(
        self, store: VotingStore, *, window_size: int, window_seconds: int, min_frames: int, quiet_seconds: int,
    ) -> None:
        self._store = store
        self._window_size = window_size
        self._window_ms = window_seconds * 1000
        self._min_frames = min_frames
        self._quiet_ms = quiet_seconds * 1000
        self._ttl = max(window_seconds, quiet_seconds) * 2

    def record(
        self, device_id: str, camera_name: str, request_id: str, timestamp_ms: int, things: list[Thing],
    ) -> list[str]:
        """Count this photo; return the kinds due a report, the surest first."""
        seen = list(dict.fromkeys(t.kind for t in things))

        def change(state: dict[str, Any]) -> list[str]:
            frames = [f for f in state.get("frames") or [] if f["ts"] > timestamp_ms - self._window_ms]
            if not any(f["rid"] == request_id for f in frames):
                frames.append({"rid": request_id, "ts": timestamp_ms, "kinds": seen})
            state["frames"] = sorted(frames, key=lambda f: f["ts"])[-self._window_size:]
            reported = {k: ts for k, ts in (state.get("reported") or {}).items() if ts > timestamp_ms - self._quiet_ms}
            for kind in seen:
                if kind in reported:
                    reported[kind] = max(reported[kind], timestamp_ms)  # still there
            state["reported"] = reported
            return [
                kind for kind in seen
                if kind not in reported and sum(kind in f["kinds"] for f in state["frames"]) >= self._min_frames
            ]

        return self._store.update(device_id, camera_name, change, ttl_seconds=self._ttl)

    def finalize(self, device_id: str, camera_name: str, kinds: Iterable[str], timestamp_ms: int) -> None:
        kinds = list(kinds)
        if not kinds:
            return

        def change(state: dict[str, Any]) -> None:
            reported = state.setdefault("reported", {})
            for kind in kinds:
                reported[kind] = max(int(reported.get(kind) or 0), timestamp_ms)

        self._store.update(device_id, camera_name, change, ttl_seconds=self._ttl)


def build_thing_voter(settings: AppSettings, store: VotingStore | None = None) -> ThingVoter:
    if store is None:
        import redis

        store = RedisVotingStore(redis.from_url(settings.redis_url, decode_responses=True), prefix=THINGS)
    return ThingVoter(
        store,
        window_size=settings.vote_window_size,
        window_seconds=settings.vote_window_seconds,
        min_frames=settings.object_min_frames,
        quiet_seconds=settings.object_quiet_seconds,
    )
