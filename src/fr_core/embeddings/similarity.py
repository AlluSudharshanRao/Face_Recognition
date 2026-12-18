"""Cosine similarity without numpy, for the few faces compared per frame."""

from __future__ import annotations

import math
from collections.abc import Sequence
from operator import mul


def cosine(a: Sequence[float] | None, b: Sequence[float] | None) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    norms = math.sqrt(sum(map(mul, a, a)) * sum(map(mul, b, b)))
    return sum(map(mul, a, b)) / norms if norms > 0 else 0.0


def best_cosine(a: Sequence[float] | None, others: Sequence[Sequence[float]]) -> float:
    return max((cosine(a, other) for other in others), default=0.0)
