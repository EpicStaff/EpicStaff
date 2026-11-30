import pytest
from domain.enums import ChunkStrategyEnum
from domain.errors import InvalidChunkingConfigError
from domain.models import ChunkingConfig
from infrastructure.naive.chunkers import build_chunker

STRATEGIES = [ChunkStrategyEnum.TOKEN, ChunkStrategyEnum.CHARACTER]


def _config(strategy: ChunkStrategyEnum, chunk_size: int, chunk_overlap: int) -> ChunkingConfig:
    return ChunkingConfig(
        chunk_strategy=strategy, chunk_size=chunk_size, chunk_overlap=chunk_overlap
    )


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap", "reason_fragment"),
    [
        (19, 0, "chunk_size 19"),
        (8001, 0, "chunk_size 8001"),
        (500_000, 0, "chunk_size 500000"),
        (8000, 1001, "chunk_overlap 1001"),
        (100, -1, "chunk_overlap -1"),
        (1001, 1000, "more than half"),
        (1000, 501, "more than half"),
        (20, 11, "more than half"),
    ],
    ids=[
        "size-below-minimum",
        "size-above-maximum",
        "size-far-above-maximum",
        "overlap-above-maximum",
        "negative-overlap",
        "one-unit-step",
        "overlap-just-over-half",
        "smallest-size-overlap-over-half",
    ],
)
def test_a_config_outside_the_limits_builds_no_chunker(
    strategy, chunk_size, chunk_overlap, reason_fragment
):
    with pytest.raises(InvalidChunkingConfigError) as raised:
        build_chunker(strategy, _config(strategy, chunk_size, chunk_overlap))

    assert reason_fragment in str(raised.value)


@pytest.mark.parametrize("strategy", STRATEGIES)
@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap"),
    [(20, 0), (20, 10), (1000, 500), (8000, 1000), (1000, 150)],
    ids=["smallest-size", "smallest-size-half-overlap", "overlap-exactly-half", "largest", "default"],
)
async def test_a_config_at_the_limits_chunks(strategy, chunk_size, chunk_overlap):
    chunker = build_chunker(strategy, _config(strategy, chunk_size, chunk_overlap))

    chunks = await chunker.chunk("word " * 50)

    assert chunks
