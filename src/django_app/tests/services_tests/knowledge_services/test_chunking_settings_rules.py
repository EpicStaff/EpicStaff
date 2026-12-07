"""The chunking rules every write of a naive document config is held to."""

import pytest

from tables.exceptions import InvalidChunkParametersException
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
        {"chunk_size": 20, "chunk_overlap": 10},
        {"chunk_size": 1001, "chunk_overlap": 500},
        {"chunk_size": 8000, "chunk_overlap": 1000},
        {"chunk_strategy": "csv", "file_type": "csv"},
    ],
    ids=[
        "smallest-size-half-overlap",
        "odd-size-overlap-rounded-down-half",
        "largest-size-and-overlap",
        "csv-strategy-on-csv",
    ],
)
def test_settings_within_every_rule_pass(settings):
    NaiveRagService.validate_chunking_settings(**{**VALID, **settings})


@pytest.mark.parametrize(
    ("settings", "fields"),
    [
        ({"chunk_size": 8001}, ["chunk_size"]),
        ({"chunk_overlap": -1}, ["chunk_overlap"]),
        ({"chunk_size": 8000, "chunk_overlap": 1001}, ["chunk_overlap"]),
        ({"chunk_size": 1001, "chunk_overlap": 501}, ["chunk_overlap"]),
        ({"chunk_strategy": "nonsense"}, ["chunk_strategy"]),
        (
            {"chunk_size": 100, "chunk_overlap": 150, "chunk_strategy": "json"},
            ["chunk_overlap", "chunk_strategy"],
        ),
    ],
    ids=[
        "size-above-maximum",
        "negative-overlap",
        "overlap-above-maximum",
        "odd-size-overlap-over-rounded-down-half",
        "unknown-strategy",
        "every-broken-rule-is-reported",
    ],
)
def test_settings_breaking_a_rule_are_refused_naming_each_field(settings, fields):
    with pytest.raises(InvalidChunkParametersException) as raised:
        NaiveRagService.validate_chunking_settings(**{**VALID, **settings})

    assert [error["field"] for error in raised.value.errors] == fields
