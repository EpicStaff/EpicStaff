from application.chunking_limits import check_chunking_limits
from application.ports import AbstractChunker
from domain.enums import ChunkStrategyEnum
from domain.errors import UnsupportedError
from domain.models import ChunkingConfig
from infrastructure.naive.chunkers import strategies

_STRATEGIES: dict[ChunkStrategyEnum, type[AbstractChunker]] = {
    ChunkStrategyEnum.CHARACTER: strategies.CharacterChunker,
    ChunkStrategyEnum.CSV: strategies.CSVChunker,
    ChunkStrategyEnum.HTML: strategies.HTMLChunker,
    ChunkStrategyEnum.JSON: strategies.JSONChunker,
    ChunkStrategyEnum.MARKDOWN: strategies.MarkdownChunker,
    ChunkStrategyEnum.TOKEN: strategies.TokenChunker,
}


def build_chunker(strategy: ChunkStrategyEnum, config: ChunkingConfig) -> AbstractChunker:
    """Create the chunker registered for `strategy`, once `config` is within the limits.

    Every chunking run (indexing, estimate, preview) builds its chunker here, so no
    document is chunked outside the limits of `application.chunking_limits`. Indexing and
    estimating also check them before reusing stored preview chunks, which skip this.

    Args:
        strategy: Chunking strategy selecting the chunker implementation.
        config: Configuration passed to the chunker.

    Raises:
        UnsupportedError: If `strategy` has no registered chunker.
        InvalidChunkingConfigError: If `config` is outside the chunking limits.
    """
    if strategy not in _STRATEGIES:
        raise UnsupportedError(that="chunker strategy", got=strategy)
    check_chunking_limits(config)
    return _STRATEGIES[strategy](config)
