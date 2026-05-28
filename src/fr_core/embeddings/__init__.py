"""Stage 5 embedding and vector search."""

from fr_core.embeddings.embedder import DeterministicEmbedder, Embedder, get_embedder
from fr_core.embeddings.match import MatchResult
from fr_core.embeddings.store import enroll_identity, search_best_match

__all__ = [
    "DeterministicEmbedder",
    "Embedder",
    "MatchResult",
    "enroll_identity",
    "get_embedder",
    "search_best_match",
]
