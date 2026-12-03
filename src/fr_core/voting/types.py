"""Vote record types."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from enum import Enum

from fr_core.schemas import FrameIncomingMessage


UNKNOWN_IDENTITY_KEY = "__unknown__"


class VoteResult(str, Enum):
    PENDING = "pending"
    COOLDOWN = "cooldown"
    COMMIT_MATCH = "commit_match"
    COMMIT_UNKNOWN = "commit_unknown"


@dataclass(frozen=True, slots=True)
class FrameVote:
    identity_id: uuid.UUID | None
    request_id: str
    ts_ms: int
    similarity: float | None
    source: FrameIncomingMessage | None = None

    def identity_key(self) -> str:
        return str(self.identity_id) if self.identity_id is not None else UNKNOWN_IDENTITY_KEY
