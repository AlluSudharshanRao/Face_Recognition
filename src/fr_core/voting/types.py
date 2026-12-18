"""Vote record types."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum
from typing import Any

from fr_core.schemas import FrameIncomingMessage


class VoteResult(str, Enum):
    PENDING = "pending"
    COOLDOWN = "cooldown"
    COMMIT_MATCH = "commit_match"
    COMMIT_UNKNOWN = "commit_unknown"


@dataclass(frozen=True, slots=True)
class SeenFace:
    """One face in one frame. ``identity_id`` is None when it matched nobody."""

    embedding: list[float]
    identity_id: uuid.UUID | None = None
    similarity: float | None = None
    clear: bool = True
    display_name: str | None = None


@dataclass(frozen=True, slots=True)
class VoteDecision:
    """What one frame meant for one person, or for the unrecognised people in it."""

    result: VoteResult
    identity_id: uuid.UUID | None = None
    similarity: float | None = None
    vote_count: int = 0
    source: FrameIncomingMessage | None = None
    # Unique per person, because one frame can produce an event for each person in it.
    event_request_id: str | None = None
    people_count: int = 1
    unclear: bool = False
    # Registered people a reported stranger matched, but too rarely to be sure.
    possible_identities: tuple[dict[str, Any], ...] = ()

    @property
    def commits(self) -> bool:
        return self.result in (VoteResult.COMMIT_MATCH, VoteResult.COMMIT_UNKNOWN)
