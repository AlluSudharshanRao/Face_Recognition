"""Consensus and cooldown evaluation over a sliding vote window."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from statistics import mean

from fr_core.schemas import FrameIncomingMessage
from fr_core.voting.store import VotingStore
from fr_core.voting.types import FrameVote, UNKNOWN_IDENTITY_KEY, VoteResult


@dataclass(frozen=True, slots=True)
class VoteDecision:
    result: VoteResult
    identity_id: uuid.UUID | None = None
    request_id: str | None = None
    similarity: float | None = None
    vote_count: int = 0
    source: FrameIncomingMessage | None = None


class TemporalVoter:
    def __init__(
        self,
        store: VotingStore,
        *,
        window_size: int,
        window_seconds: int,
        min_matches: int,
        cooldown_seconds: int,
    ) -> None:
        self._store = store
        self._window_size = window_size
        self._window_seconds = window_seconds
        self._min_matches = min_matches
        self._cooldown_seconds = cooldown_seconds

    def record(
        self,
        *,
        device_id: str,
        camera_name: str,
        request_id: str,
        timestamp_ms: int,
        identity_id: uuid.UUID | None,
        similarity: float | None,
        defer_finalize: bool = False,
        source: FrameIncomingMessage | None = None,
    ) -> VoteDecision:
        vote = FrameVote(
            identity_id=identity_id,
            request_id=request_id,
            ts_ms=timestamp_ms,
            similarity=similarity,
            source=source,
        )
        ttl = max(self._window_seconds * 2, 60)
        votes = self._store.list_votes(device_id, camera_name)
        if not any(previous.request_id == request_id for previous in votes):
            self._store.append_vote(
                device_id, camera_name, vote, window_size=self._window_size, ttl_seconds=ttl,
            )
            votes = [vote, *votes[:self._window_size - 1]]

        recent = _votes_in_window(votes, timestamp_ms=timestamp_ms, window_seconds=self._window_seconds)
        winner = _pick_winner(recent, min_matches=self._min_matches)
        if winner is None:
            return VoteDecision(result=VoteResult.PENDING, vote_count=len(recent))

        identity_key = winner.identity_key()
        if self._store.is_on_cooldown(device_id, camera_name, identity_key):
            return VoteDecision(
                result=VoteResult.COOLDOWN,
                identity_id=winner.identity_id,
                request_id=winner.request_id,
                similarity=winner.similarity,
                vote_count=_count_key(recent, identity_key),
            )

        if not defer_finalize:
            self.finalize(device_id, camera_name, request_id, winner.identity_id)

        return VoteDecision(
            result=VoteResult.COMMIT_MATCH if winner.identity_id is not None else VoteResult.COMMIT_UNKNOWN,
            identity_id=winner.identity_id,
            request_id=winner.request_id,
            similarity=winner.similarity,
            vote_count=_count_key(recent, identity_key),
            source=winner.source,
        )


    def finalize(
        self, device_id: str, camera_name: str, request_id: str, identity_id: uuid.UUID | None,
    ) -> None:
        self._store.finalize(
            device_id, camera_name, request_id,
            str(identity_id) if identity_id is not None else UNKNOWN_IDENTITY_KEY,
            cooldown_seconds=self._cooldown_seconds,
        )


def _votes_in_window(votes: list[FrameVote], *, timestamp_ms: int, window_seconds: int) -> list[FrameVote]:
    cutoff = timestamp_ms - (window_seconds * 1000)
    return [v for v in votes if cutoff <= v.ts_ms <= timestamp_ms]


def _count_key(votes: list[FrameVote], identity_key: str) -> int:
    return sum(1 for v in votes if v.identity_key() == identity_key)


def _pick_winner(votes: list[FrameVote], *, min_matches: int) -> FrameVote | None:
    if not votes:
        return None

    buckets: dict[str, list[FrameVote]] = {}
    for vote in votes:
        buckets.setdefault(vote.identity_key(), []).append(vote)

    best_key: str | None = None
    best_count = 0
    best_avg_similarity = -1.0

    for key, bucket in buckets.items():
        count = len(bucket)
        if count < min_matches:
            continue
        sims = [v.similarity for v in bucket if v.similarity is not None]
        avg_sim = mean(sims) if sims else 0.0
        if count > best_count or (count == best_count and avg_sim > best_avg_similarity):
            best_key = key
            best_count = count
            best_avg_similarity = avg_sim

    if best_key is None:
        return None

    bucket = buckets[best_key]
    return max(
        bucket,
        key=lambda v: (v.similarity if v.similarity is not None else 0.0, v.ts_ms),
    )
