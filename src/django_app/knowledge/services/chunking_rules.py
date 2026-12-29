"""The chunk size and overlap rule shared by naive and GraphRAG chunking settings.

Both chunkers step by `chunk_size - chunk_overlap`, so the rule and its error messages must
be the same for both; knowledge_new enforces it again in `application/chunking_limits.py`.
"""


def max_chunk_overlap(chunk_size: int) -> int:
    """Return the largest overlap allowed for chunks of `chunk_size`.

    Each chunk must advance by at least half its size. A smaller step multiplies the
    chunk count, the stored text and the embedding calls (for GraphRAG also one
    entity-extraction LLM call per chunk) by up to `chunk_size`; half keeps the chunked
    output at most about twice the document.
    """
    return chunk_size // 2


def clamp_released_chunk_overlap(chunk_size: int, chunk_overlap: int, *, max_overlap: int) -> int:
    """Return `chunk_overlap` lowered to `max_chunk_overlap` if an earlier release accepted it.

    Releases before the half-size rule accepted any overlap up to the chunker's
    `max_overlap` and below the size, so archives can carry one above half the size. Such
    an overlap is lowered to half; any other value comes back unchanged, for the
    validators to accept or refuse. The `clamp_chunk_overlap_to_half_size` data migration
    clamped stored configs the same way.
    """
    if max_chunk_overlap(chunk_size) < chunk_overlap < chunk_size and chunk_overlap <= max_overlap:
        return max_chunk_overlap(chunk_size)
    return chunk_overlap


def chunk_size_and_overlap_errors(
    chunk_size: int,
    chunk_overlap: int,
    *,
    size_bounds: tuple[int, int],
    overlap_bounds: tuple[int, int],
) -> dict[str, list[str]]:
    """Return the broken size and overlap rules as `{field: [message]}`, empty when none is.

    The shape is the detail `InvalidChunkParametersException` takes, so the error
    envelope names each field in `attr`.

    Args:
        size_bounds: Inclusive (minimum, maximum) chunk size of the chunker.
        overlap_bounds: Inclusive (minimum, maximum) chunk overlap of the chunker.
    """
    min_size, max_size = size_bounds
    min_overlap, max_overlap = overlap_bounds
    errors: dict[str, list[str]] = {}
    if not min_size <= chunk_size <= max_size:
        errors["chunk_size"] = [f"'chunk_size' must be between {min_size} and {max_size}"]
    if not min_overlap <= chunk_overlap <= max_overlap:
        errors["chunk_overlap"] = [
            f"'chunk_overlap' must be between {min_overlap} and {max_overlap}"
        ]
    elif chunk_overlap > max_chunk_overlap(chunk_size):
        errors["chunk_overlap"] = ["'chunk_overlap' must be at most half of 'chunk_size'"]
    return errors
