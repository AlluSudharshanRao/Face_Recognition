from __future__ import annotations

import uuid

import pytest

from fr_core.voting.engine import TemporalVoter, VoteResult
from fr_core.voting.store import InMemoryVotingStore


@pytest.mark.unit
def test_consensus_requires_min_matches() -> None:
    store = InMemoryVotingStore()
    voter = TemporalVoter(
        store,
        window_size=5,
        window_seconds=60,
        min_matches=3,
        cooldown_seconds=30,
    )
    identity_id = uuid.uuid4()
    device, camera = "dev-v", "front"

    for i in range(2):
        decision = voter.record(
            device_id=device,
            camera_name=camera,
            request_id=f"req-{i}",
            timestamp_ms=1_710_000_000_000 + i,
            identity_id=identity_id,
            similarity=0.95,
        )
        assert decision.result == VoteResult.PENDING

    decision = voter.record(
        device_id=device,
        camera_name=camera,
        request_id="req-2",
        timestamp_ms=1_710_000_000_002,
        identity_id=identity_id,
        similarity=0.96,
    )
    assert decision.result == VoteResult.COMMIT_MATCH
    assert decision.identity_id == identity_id
    assert decision.vote_count >= 3


@pytest.mark.unit
def test_cooldown_suppresses_second_commit() -> None:
    store = InMemoryVotingStore()
    voter = TemporalVoter(
        store,
        window_size=5,
        window_seconds=60,
        min_matches=2,
        cooldown_seconds=300,
    )
    identity_id = uuid.uuid4()
    device, camera = "dev-cd", "door"

    voter.record(
        device_id=device,
        camera_name=camera,
        request_id="req-a",
        timestamp_ms=1000,
        identity_id=identity_id,
        similarity=0.9,
    )
    first = voter.record(
        device_id=device,
        camera_name=camera,
        request_id="req-b",
        timestamp_ms=1001,
        identity_id=identity_id,
        similarity=0.91,
    )
    assert first.result == VoteResult.COMMIT_MATCH

    # Votes were cleared on commit; build a new window, then hit cooldown on consensus.
    mid = voter.record(
        device_id=device,
        camera_name=camera,
        request_id="req-c",
        timestamp_ms=1002,
        identity_id=identity_id,
        similarity=0.92,
    )
    assert mid.result == VoteResult.PENDING

    blocked = voter.record(
        device_id=device,
        camera_name=camera,
        request_id="req-d",
        timestamp_ms=1003,
        identity_id=identity_id,
        similarity=0.93,
    )
    assert blocked.result == VoteResult.COOLDOWN


@pytest.mark.unit
def test_unknown_consensus_commits_unknown() -> None:
    store = InMemoryVotingStore()
    voter = TemporalVoter(
        store,
        window_size=5,
        window_seconds=60,
        min_matches=3,
        cooldown_seconds=30,
    )
    device, camera = "dev-u", "gate"

    for i in range(3):
        decision = voter.record(
            device_id=device,
            camera_name=camera,
            request_id=f"u-{i}",
            timestamp_ms=2000 + i,
            identity_id=None,
            similarity=None,
        )
    assert decision.result == VoteResult.COMMIT_UNKNOWN
