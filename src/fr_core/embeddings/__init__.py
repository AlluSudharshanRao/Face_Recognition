"""Stage 5 embedding and vector search."""

from fr_core.embeddings.embedder import (
    DeterministicEmbedder,
    Embedder,
    FaceEmbedding,
    FaceNotFoundError,
    clear_embedder_cache,
    get_embedder,
)
from fr_core.embeddings.match import MatchResult
from fr_core.embeddings.store import (
    add_embedding,
    create_identity,
    deactivate_identity,
    enroll_identity,
    list_identities,
    search_best_match,
    search_matches,
)

__all__ = [
    "DeterministicEmbedder",
    "Embedder",
    "FaceEmbedding",
    "FaceNotFoundError",
    "MatchResult",
    "add_embedding",
    "clear_embedder_cache",
    "create_identity",
    "deactivate_identity",
    "enroll_identity",
    "get_embedder",
    "list_identities",
    "search_best_match",
    "search_matches",
]
