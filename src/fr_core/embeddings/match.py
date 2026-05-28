"""Match result from vector search."""

from __future__ import annotations

import uuid
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class MatchResult:
    identity_id: uuid.UUID
    display_name: str
    similarity: float
