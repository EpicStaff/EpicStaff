import pytest
from application.chunking_limits import check_graph_chunking_limits
from domain.errors import InvalidChunkingConfigError


@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap"),
    [(100, 0), (100, 50), (1200, 100), (10000, 5000), (5001, 2500)],
    ids=[
        "smallest-size",
        "smallest-size-half-overlap",
        "default",
        "largest-size-and-overlap",
        "odd-size-overlap-rounded-down-half",
    ],
)
def test_graph_settings_within_the_limits_pass(chunk_size, chunk_overlap):
    check_graph_chunking_limits(chunk_size, chunk_overlap)


@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap", "reason_fragment"),
    [
        (99, 0, "chunk_size 99"),
        (10001, 0, "chunk_size 10001"),
        (10000, 5001, "chunk_overlap 5001"),
        (1000, -1, "chunk_overlap -1"),
        (5001, 5000, "more than half"),
        (5001, 2501, "more than half"),
        (100, 51, "more than half"),
    ],
    ids=[
        "size-below-minimum",
        "size-above-maximum",
        "overlap-above-maximum",
        "negative-overlap",
        "one-token-step",
        "odd-size-overlap-over-rounded-down-half",
        "smallest-size-overlap-over-half",
    ],
)
def test_graph_settings_outside_the_limits_are_refused(chunk_size, chunk_overlap, reason_fragment):
    with pytest.raises(InvalidChunkingConfigError) as raised:
        check_graph_chunking_limits(chunk_size, chunk_overlap)

    assert reason_fragment in str(raised.value)
