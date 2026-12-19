"""Construct a configured temporal voter."""

from __future__ import annotations

import redis

from fr_core.settings import AppSettings
from fr_core.voting.engine import TemporalVoter
from fr_core.voting.store import RedisVotingStore, VotingStore


def build_voter(settings: AppSettings, store: VotingStore | None = None) -> TemporalVoter:
    if store is None:
        client = redis.from_url(settings.redis_url, decode_responses=True)
        store = RedisVotingStore(client)
    return TemporalVoter(
        store,
        window_size=settings.vote_window_size,
        window_seconds=settings.vote_window_seconds,
        min_matches=settings.vote_min_matches,
        cooldown_seconds=settings.event_cooldown_seconds,
        same_person_similarity=settings.match_min_similarity,
    )
