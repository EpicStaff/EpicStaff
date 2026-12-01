"""Tests for app.output.schema helpers."""

from __future__ import annotations

import copy

import jsonschema
import pytest
from app.exceptions import InvalidOutputSchemaError
from app.output.schema import _validator, add_usage, as_object_schema, validate_output
from shared.models.agent_service import TokenUsage

# ---------------------------------------------------------------------------
# as_object_schema
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "schema",
    [{"type": "string"}, {"type": "array", "items": {"type": "integer"}}],
    ids=["string", "array"],
)
def test_non_object_schema_is_wrapped_under_result(schema):
    result, wrapped = as_object_schema(schema)

    assert wrapped is True
    assert (result["type"], result["properties"], result["required"]) == ("object", {"result": schema}, ["result"])


def test_object_schema_is_used_as_is():
    schema = {"type": "object", "properties": {"name": {"type": "string"}}}

    assert as_object_schema(schema) == (schema, False)


@pytest.mark.parametrize(
    "schema",
    [
        # A bare field map has no top-level type, so it is not a recognizable schema.
        {"reasoning": {"type": "string", "description": "why"}},
        {"properties": {"x": {"type": "string"}}},
        "not-a-schema",
    ],
    ids=["bare-field-map", "no-type", "not-a-dict"],
)
def test_unrecognizable_schema_is_refused(schema):
    with pytest.raises(InvalidOutputSchemaError):
        as_object_schema(schema)


# ---------------------------------------------------------------------------
# validate_output
# ---------------------------------------------------------------------------


def test_validate_output_ok_for_valid_data():
    schema = {
        "type": "object",
        "properties": {"x": {"type": "integer"}},
        "required": ["x"],
    }
    outcome = validate_output({"x": 42}, schema)
    assert outcome.ok is True
    assert outcome.parsed == {"x": 42}
    assert outcome.error is None


def test_validate_output_error_for_invalid_data():
    schema = {
        "type": "object",
        "properties": {"x": {"type": "integer"}},
        "required": ["x"],
    }
    outcome = validate_output({"x": "not-an-int"}, schema)
    assert outcome.ok is False
    assert outcome.error is not None
    assert len(outcome.error) > 0


def test_validate_output_error_for_missing_required():
    schema = {
        "type": "object",
        "properties": {"x": {"type": "integer"}},
        "required": ["x"],
    }
    outcome = validate_output({}, schema)
    assert outcome.ok is False
    assert outcome.error is not None


def test_validate_output_raises_invalid_output_schema_error_for_meta_invalid_schema():
    """A schema that fails jsonschema's own meta-validation surfaces as
    InvalidOutputSchemaError instead of an anonymous SchemaError crash."""
    schema = {"type": "object", "properties": "garbage"}

    with pytest.raises(InvalidOutputSchemaError):
        validate_output({"x": 1}, schema)


@pytest.mark.parametrize("obj", [{"x": "a", "y": 1}, {}, {"x": 1, "y": 2}], ids=["two-errors", "missing", "y-wrong"])
def test_validate_output_reuses_validator_and_matches_jsonschema_message(obj):
    schema = {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "string"}}, "required": ["x"]}
    with pytest.raises(jsonschema.ValidationError) as expected:
        jsonschema.validate(obj, schema)
    validate_output({"x": 1}, dict(schema))
    hits = _validator.cache_info().hits

    outcome = validate_output(obj, dict(schema))

    assert outcome.error == expected.value.message
    assert _validator.cache_info().hits == hits + 1


# ---------------------------------------------------------------------------
# validate_output: JSON-encoded objects and arrays
# ---------------------------------------------------------------------------

METADATA_SCHEMA = {
    "type": "object",
    "properties": {
        "metadata": {"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]},
        "tags": {"type": "array", "items": {"type": "string"}},
        "rows": {"type": "array", "items": {"type": "object"}},
        "optional": {"type": ["object", "null"]},
        "note": {"type": ["object", "string"]},
    },
    "required": ["metadata"],
}


@pytest.mark.parametrize(
    ("obj", "expected"),
    [
        ({"metadata": '{"a": 1}'}, {"metadata": {"a": 1}}),
        ({"metadata": {"a": 1}, "tags": '["x", "y"]'}, {"metadata": {"a": 1}, "tags": ["x", "y"]}),
        ({"metadata": {"a": 1}, "rows": ['{"b": 2}']}, {"metadata": {"a": 1}, "rows": [{"b": 2}]}),
        ({"metadata": {"a": 1}, "optional": '{"c": 3}'}, {"metadata": {"a": 1}, "optional": {"c": 3}}),
        (
            {"metadata": '{"a": 1}', "note": '{"d": 4}', "unknown": "[5]"},
            {"metadata": {"a": 1}, "note": '{"d": 4}', "unknown": "[5]"},
        ),
    ],
    ids=["nested-object", "array", "object-in-array", "nullable-object", "string-allowed-or-unknown-kept"],
)
def test_validate_output_decodes_json_encoded_containers(obj, expected):
    original = copy.deepcopy(obj)

    outcome = validate_output(obj, METADATA_SCHEMA)

    assert (outcome.ok, outcome.repaired, outcome.parsed) == (True, True, expected)
    assert obj == original


def test_validate_output_decodes_a_json_encoded_top_level_array():
    outcome = validate_output("[1, 2]", {"type": "array", "items": {"type": "integer"}})

    assert (outcome.ok, outcome.repaired, outcome.parsed) == (True, True, [1, 2])


def test_validate_output_leaves_json_in_a_string_field_as_a_string():
    schema = {"type": "object", "properties": {"note": {"type": "string"}}}

    outcome = validate_output({"note": '{"a": 1}'}, schema)

    assert (outcome.ok, outcome.repaired, outcome.parsed) == (True, False, {"note": '{"a": 1}'})


@pytest.mark.parametrize(
    ("metadata", "expected_error"),
    [
        ("{not json", "'{not json' is not of type 'object'"),
        ("[1]", "'[1]' is not of type 'object'"),
        ('{"a": "one"}', '\'{"a": "one"}\' is not of type \'object\''),
    ],
    ids=["invalid-json", "wrong-container", "decoded-still-invalid"],
)
def test_validate_output_reports_the_original_error_when_decoding_does_not_help(metadata, expected_error):
    outcome = validate_output({"metadata": metadata}, METADATA_SCHEMA)

    assert (outcome.ok, outcome.repaired, outcome.parsed, outcome.error) == (False, False, None, expected_error)


# ---------------------------------------------------------------------------
# add_usage
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("other", "expected"),
    [
        (
            TokenUsage(prompt_tokens=7, completion_tokens=2, total_tokens=9, cached_prompt_tokens=1, total_cost_usd=0.002),
            (12, 5, 17, 3, 0.003),
        ),
        (TokenUsage(), (5, 3, 8, 2, 0.001)),
    ],
    ids=["sum", "zero"],
)
def test_add_usage_sums_every_field(other, expected):
    usage = TokenUsage(prompt_tokens=5, completion_tokens=3, total_tokens=8, cached_prompt_tokens=2, total_cost_usd=0.001)

    result = add_usage(usage, other)

    assert (result.prompt_tokens, result.completion_tokens, result.total_tokens, result.cached_prompt_tokens) == expected[:4]
    assert result.total_cost_usd == pytest.approx(expected[4])
