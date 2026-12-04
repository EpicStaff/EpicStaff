"""The chunking rules every write of a naive document config is held to."""

import pytest

from tables.exceptions import InvalidChunkParametersException
from tables.services.knowledge_services.chunking_rules import clamp_released_chunk_overlap
from tables.services.knowledge_services.naive_rag_service import NaiveRagService

VALID = {
    "chunk_strategy": "token",
    "chunk_size": 1000,
    "chunk_overlap": 150,
    "additional_params": {},
    "file_type": "txt",
}


@pytest.mark.parametrize(
    "settings",
    [
        {"chunk_size": 20, "chunk_overlap": 0},
        {"chunk_size": 20, "chunk_overlap": 10},
        {"chunk_size": 1000, "chunk_overlap": 500},
        {"chunk_size": 1001, "chunk_overlap": 500},
        {"chunk_size": 8000, "chunk_overlap": 1000},
        {"chunk_strategy": "character"},
        {"chunk_strategy": "csv", "file_type": "csv"},
        {"chunk_strategy": "markdown", "file_type": "md"},
        {"additional_params": {"character": {"regex": "x" * 256}}},
    ],
    ids=[
        "smallest-size",
        "smallest-size-half-overlap",
        "overlap-exactly-half",
        "odd-size-overlap-rounded-down-half",
        "largest-size-and-overlap",
        "universal-strategy",
        "csv-strategy-on-csv",
        "markdown-strategy-on-md",
        "regex-at-the-limit",
    ],
)
def test_settings_within_every_rule_pass(settings):
    NaiveRagService.validate_chunking_settings(**{**VALID, **settings})


@pytest.mark.parametrize(
    ("settings", "fields"),
    [
        ({"chunk_size": 19, "chunk_overlap": 0}, ["chunk_size"]),
        ({"chunk_size": 8001}, ["chunk_size"]),
        ({"chunk_size": 500_000, "chunk_overlap": 0}, ["chunk_size"]),
        ({"chunk_overlap": -1}, ["chunk_overlap"]),
        ({"chunk_size": 8000, "chunk_overlap": 1001}, ["chunk_overlap"]),
        ({"chunk_size": 1001, "chunk_overlap": 1000}, ["chunk_overlap"]),
        ({"chunk_size": 1000, "chunk_overlap": 501}, ["chunk_overlap"]),
        ({"chunk_size": 1001, "chunk_overlap": 501}, ["chunk_overlap"]),
        ({"chunk_size": 20, "chunk_overlap": 11}, ["chunk_overlap"]),
        ({"chunk_strategy": "csv"}, ["chunk_strategy"]),
        ({"chunk_strategy": "nonsense"}, ["chunk_strategy"]),
        ({"additional_params": [1]}, ["additional_params"]),
        (
            {"additional_params": {"character": {"regex": "x" * 257}}},
            ["additional_params.character.regex"],
        ),
        (
            {"chunk_size": 100, "chunk_overlap": 150, "chunk_strategy": "json"},
            ["chunk_overlap", "chunk_strategy"],
        ),
    ],
    ids=[
        "size-below-minimum",
        "size-above-maximum",
        "size-far-above-maximum",
        "negative-overlap",
        "overlap-above-maximum",
        "one-unit-step",
        "overlap-just-over-half",
        "odd-size-overlap-over-rounded-down-half",
        "smallest-size-overlap-over-half",
        "strategy-not-allowed-for-the-file-type",
        "unknown-strategy",
        "params-not-an-object",
        "regex-over-the-limit",
        "every-broken-rule-is-reported",
    ],
)
def test_settings_breaking_a_rule_are_refused_naming_each_field(settings, fields):
    with pytest.raises(InvalidChunkParametersException) as raised:
        NaiveRagService.validate_chunking_settings(**{**VALID, **settings})

    assert [error["field"] for error in raised.value.errors] == fields


@pytest.mark.parametrize(
    ("chunk_size", "chunk_overlap", "expected"),
    [
        (200, 150, 100),
        (201, 101, 100),
        (1001, 1000, 500),
        (200, 101, 100),
        (200, 100, 100),
        (200, 0, 0),
        (200, 200, 200),
        (200, 250, 250),
        (3000, 1001, 1001),
        (500_000, 499_999, 499_999),
    ],
    ids=[
        "over-half-clamped",
        "odd-size-clamped-to-rounded-down-half",
        "one-below-size-clamped",
        "one-over-half-clamped",
        "at-half-kept",
        "zero-kept",
        "equal-to-size-left-for-the-validator",
        "above-size-left-for-the-validator",
        "above-the-chunker-maximum-left-for-the-validator",
        "far-above-every-limit-left-for-the-validator",
    ],
)
def test_only_an_overlap_an_earlier_release_accepted_is_clamped(
    chunk_size, chunk_overlap, expected
):
    assert (
        clamp_released_chunk_overlap(chunk_size, chunk_overlap, max_overlap=1000) == expected
    )
