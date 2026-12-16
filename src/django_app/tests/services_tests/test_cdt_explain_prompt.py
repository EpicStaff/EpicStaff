import pytest

from tables.services.cdt_explain.context import render_block
from tables.services.cdt_explain.system_prompt import build_system_prompt


def test_only_requested_sections_are_loaded():
    condition_only = build_system_prompt(["condition"])

    assert "Condition blocks" in condition_only
    assert "AI prompt blocks" not in condition_only
    assert "Assignment blocks" not in condition_only


@pytest.mark.parametrize(
    ("block_types", "same_as"),
    [
        (["post_computation"], ["pre_computation"]),
        (["pre_computation", "post_computation"], ["pre_computation"]),
        (["prompt", "condition"], ["condition", "prompt"]),
        (["condition"] * 40 + ["manipulation"] * 12, ["condition", "manipulation"]),
    ],
    ids=["pre-post-share", "pre-post-dedup", "arrival-order", "step-count"],
)
def test_prompt_depends_only_on_the_set_of_sections(block_types, same_as):
    """Byte-identical prompts keep the prefix cacheable and let blocks be batched by type."""
    assert build_system_prompt(block_types) == build_system_prompt(same_as)


def test_unknown_block_type_is_rejected():
    with pytest.raises(ValueError, match="agent_evaluation"):
        build_system_prompt(["condition", "agent_evaluation"])


def _condition(expression, field_expressions):
    return {
        "id": "row-3:decision",
        "block": "condition",
        "rule_name": "Refund inside the return window",
        "order": 4,
        "enabled": True,
        "expression": expression,
        "field_expressions": field_expressions,
        "continue_after_match": False,
        "route_code": None,
        "on_match": {"prompt": None, "sets_variables": False, "goes_to": None},
        "on_no_match": "next_rule",
    }


@pytest.mark.parametrize(
    ("expression", "field_expressions", "clause", "occurrences"),
    [
        ('@intent == "refund" and @urgency == "high"', {"urgency": '== "high"'}, '@urgency == "high"', 1),
        ('@intent == "refund"', {"urgency": '== "high"'}, '@urgency == "high"', 1),
        (None, {"status": '"start"'}, '@status == "start"', 1),
    ],
    ids=["duplicate-of-expression-once", "new-clause-kept", "bare-value-is-equality"],
)
def test_condition_clauses_are_described_once_each(expression, field_expressions, clause, occurrences):
    rendered = render_block(_condition(expression, field_expressions), 1, 1)

    assert rendered.count(clause) == occurrences


def test_long_computation_code_is_capped():
    rendered = render_block(
        {
            "id": "spine:pre-computation",
            "block": "pre_computation",
            "code": "x = 1\n" * 5000,
            "libraries": ["re"],
            "input_map": {"message": "variables.message"},
            "output_variable_path": "context",
        },
        1,
        1,
    )

    assert len(rendered) < 4000
