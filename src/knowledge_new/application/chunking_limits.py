"""Bounds of a chunking config, checked before any document is chunked or embedded.

django_app validates the same bounds in `tables/constants/knowledge_constants.py` (the
GraphRAG ones prefixed `GRAPHRAG_`) and the overlap rule in
`tables/services/knowledge_services/chunking_rules.py`; they are repeated here so this
service does not rely on its caller to protect it. The indexers check the config of every
run, including a naive run that reuses stored preview chunks, so a config stored before
the limits, or written by a path that skipped them, fails its own document (naive) or its
run (GraphRAG) instead of being embedded.
"""

from domain.errors import InvalidChunkingConfigError
from domain.models import ChunkingConfig

__all__ = [
    "GRAPH_MAX_CHUNK_OVERLAP",
    "GRAPH_MAX_CHUNK_SIZE",
    "GRAPH_MIN_CHUNK_OVERLAP",
    "GRAPH_MIN_CHUNK_SIZE",
    "MAX_CHUNK_OVERLAP",
    "MAX_CHUNK_SIZE",
    "MIN_CHUNK_OVERLAP",
    "MIN_CHUNK_SIZE",
    "check_chunking_limits",
    "check_graph_chunking_limits",
    "max_chunk_overlap",
]

MIN_CHUNK_SIZE = 20
MAX_CHUNK_SIZE = 8000
MIN_CHUNK_OVERLAP = 0
MAX_CHUNK_OVERLAP = 1000

GRAPH_MIN_CHUNK_SIZE = 100
GRAPH_MAX_CHUNK_SIZE = 10000
GRAPH_MIN_CHUNK_OVERLAP = 0
GRAPH_MAX_CHUNK_OVERLAP = 5000


def max_chunk_overlap(chunk_size: int) -> int:
    """Return the largest overlap allowed for chunks of `chunk_size`.

    The chunkers step by `chunk_size - chunk_overlap`, so a small step multiplies the
    chunk count, the stored text and the embedding calls (for GraphRAG also one
    entity-extraction LLM call per chunk) by up to `chunk_size`. Each chunk advancing by
    at least half its size keeps the output at most about twice the document.
    """
    return chunk_size // 2


def check_chunking_limits(config: ChunkingConfig) -> None:
    """Refuse a naive chunking config outside the naive bounds.

    Raises:
        InvalidChunkingConfigError: The size, the overlap, or the overlap for that size
            is out of bounds.
    """
    _check_limits(
        config.chunk_size,
        config.chunk_overlap,
        size_bounds=(MIN_CHUNK_SIZE, MAX_CHUNK_SIZE),
        overlap_bounds=(MIN_CHUNK_OVERLAP, MAX_CHUNK_OVERLAP),
    )


def check_graph_chunking_limits(chunk_size: int, chunk_overlap: int) -> None:
    """Refuse GraphRAG chunking settings outside the GraphRAG bounds.

    Raises:
        InvalidChunkingConfigError: The size, the overlap, or the overlap for that size
            is out of bounds.
    """
    _check_limits(
        chunk_size,
        chunk_overlap,
        size_bounds=(GRAPH_MIN_CHUNK_SIZE, GRAPH_MAX_CHUNK_SIZE),
        overlap_bounds=(GRAPH_MIN_CHUNK_OVERLAP, GRAPH_MAX_CHUNK_OVERLAP),
    )


def _check_limits(
    chunk_size: int,
    chunk_overlap: int,
    *,
    size_bounds: tuple[int, int],
    overlap_bounds: tuple[int, int],
) -> None:
    min_size, max_size = size_bounds
    min_overlap, max_overlap = overlap_bounds
    if not min_size <= chunk_size <= max_size:
        raise InvalidChunkingConfigError(
            reason=f"chunk_size {chunk_size} is not between {min_size} and {max_size}"
        )
    if not min_overlap <= chunk_overlap <= max_overlap:
        raise InvalidChunkingConfigError(
            reason=f"chunk_overlap {chunk_overlap} is not between {min_overlap} and {max_overlap}"
        )
    if chunk_overlap > max_chunk_overlap(chunk_size):
        raise InvalidChunkingConfigError(
            reason=f"chunk_overlap {chunk_overlap} is more than half of chunk_size {chunk_size}"
        )
