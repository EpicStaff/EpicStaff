"""Tests for app.output.schema helpers.

validate_output is tested through its async API in test_validation_worker.py.
"""

from __future__ import annotations

import pytest
from app.exceptions import InvalidOutputSchemaError
from app.output.schema import add_usage, as_object_schema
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
    ("schema", "schema_content"),
    [
        # A bare field map has no top-level type, so it is not a recognizable schema.
        ({"reasoning": {"type": "string", "description": "why"}}, "reasoning"),
        ({"properties": {"customer_ssn": {"type": "string"}}}, "customer_ssn"),
        ("not-a-schema", "not-a-schema"),
    ],
    ids=["bare-field-map", "no-type", "not-a-dict"],
)
def test_unrecognizable_schema_is_refused(schema, schema_content):
    """A schema without a top-level "type" is refused with an error that says so. This
    error does not echo the org-written schema back into logs and run results; other
    schema errors may quote the offending part so the user can fix it."""
    with pytest.raises(InvalidOutputSchemaError, match='top-level "type"') as raised:
        as_object_schema(schema)

    assert schema_content not in str(raised.value)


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
