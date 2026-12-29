import time

import pytest

from agents.import_export.constants import OWNED_SURFACE_ENTRIES_KEY
from import_export.enums import EntityType
from utils.naming import clean_base_name, ensure_unique_identifier, ensure_unique_slug
from agents.import_export.agent_surface_preparation import nest_owned_surface_entries


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Tool #2", "Tool"),
        ("Tool#2", "Tool"),
        ("  Tool #2  ", "Tool"),
        ("A #1 #2", "A #1"),
        ("#2", "#2"),
        ("Tool #2a", "Tool #2a"),
        ("Line one\nLine two #2", "Line one\nLine two #2"),
        ("Tool #²", "Tool #²"),
    ],
)
def test_clean_base_name_strips_only_a_trailing_number_suffix(name, expected):
    assert clean_base_name(name) == expected


@pytest.mark.parametrize(
    "name",
    [
        pytest.param("a" + " " * 20_000 + "b", id="no-hash"),
        pytest.param("a" + " " * 20_000 + "#", id="hash-without-number"),
        pytest.param("a" + " " * 5_000 + "#" + " " * 5_000 + "b", id="hash-then-letter"),
    ],
)
def test_clean_base_name_runs_in_linear_time_on_long_inner_whitespace(name):
    # Sized so the former quadratic regex took about a second per case.
    started = time.perf_counter()

    result = clean_base_name(name)

    assert time.perf_counter() - started < 0.1
    assert result == name


def test_ensure_unique_slug_keeps_the_suffix_within_the_max_length():
    base = "a" * 255
    assert ensure_unique_slug(base, [base], max_length=255) == "a" * 253 + "-2"


@pytest.mark.parametrize(
    ("name", "existing", "expected"),
    [
        pytest.param("MyAgent", ["MyAgent", "MyAgent #2"], "MyAgent #3", id="next-number"),
        pytest.param(
            "MyAgent", ["MyAgent", "MyAgent #2", "MyAgent #4"], "MyAgent #3", id="fills-a-gap"
        ),
        # A numbered collision never collapses back to the free plain base name.
        pytest.param("MyAgent #5", ["MyAgent #5"], "MyAgent #2", id="numbered-name"),
    ],
)
def test_ensure_unique_identifier(name, existing, expected):
    assert ensure_unique_identifier(name, existing) == expected


@pytest.mark.parametrize(
    ("name", "existing", "expected"),
    [
        # 251 + " #2" would overflow 255: numbered inside the family cut to 249.
        pytest.param("X" * 251, ["X" * 251], "X" * 249 + " #2", id="taken-name-numbered-in-cut-family"),
        # A different over-long name with the same cut shares that family's numbers.
        pytest.param(
            "X" * 252, ["X" * 252, "X" * 249 + " #2"], "X" * 249 + " #3", id="cut-family-shared"
        ),
        pytest.param("X" * 255, ["other"], "X" * 255, id="free-name-returned-whole"),
    ],
)
def test_ensure_unique_identifier_fits_the_numbered_name_within_max_length(name, existing, expected):
    assert ensure_unique_identifier(name, existing, max_length=255) == expected


def test_nest_owned_surface_entries_takes_owned_entries_only_from_the_file():
    export_data = {
        EntityType.SURFACE: [{"id": 1, "name": "owned"}, {"id": 2, "name": "shared"}],
        EntityType.AGENT_DEFINITION: [
            {"id": 10, "owned_surfaces": [1, 99], OWNED_SURFACE_ENTRIES_KEY: ["forged"]},
            {"id": 11, "owned_surfaces": [1]},
        ],
        "main_entity": EntityType.GRAPH,
    }

    nested = nest_owned_surface_entries(export_data)

    assert nested[EntityType.SURFACE] == [{"id": 2, "name": "shared"}]
    first_agent, second_agent = nested[EntityType.AGENT_DEFINITION]
    # An id without a Surface entry (99) is dropped; a forged value is replaced;
    # a surface goes to its first owner only.
    assert first_agent[OWNED_SURFACE_ENTRIES_KEY] == [{"id": 1, "name": "owned"}]
    assert second_agent[OWNED_SURFACE_ENTRIES_KEY] == []
