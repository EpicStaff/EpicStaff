from typing import Literal

import pytest
from ai_models.domain.value_types import ValueTypeRegistry
from jsonschema import Draft202012Validator

from tests.ai_models_tests.factories import make_model, make_parameter


def _accepts(fragment: dict, value) -> bool:
    return Draft202012Validator(fragment).is_valid(value)


@pytest.mark.parametrize(
    ("value_type", "control", "default", "value", "accepted"),
    [
        # A setting whose default is "not set" may be stored as null; one with a default may not.
        ("number", "slider", None, None, True),
        ("boolean", "toggle", False, None, False),
        ("number", "slider", None, "1", False),
        ("integer", "stepper", None, 1.5, False),
        ("text_list", "chips", None, ["END", "STOP"], True),
        ("text_list", "chips", None, "END", False),
        ("json", "json", None, {"1": 2.0}, True),
    ],
)
def test_fragment_accepts_only_values_of_its_type(value_type, control, default, value, accepted):
    spec = make_parameter("setting", value_type=value_type, control=control, default=default)

    fragment = ValueTypeRegistry().get(value_type).schema_fragment(spec, None)

    assert _accepts(fragment, value) is accepted


def test_fragment_carries_the_hints_the_settings_form_reads():
    spec = make_parameter(
        "top_p", control="percent", group="sampling", default=1.0, minimum=0.01, maximum=1.0, step=0.01
    )

    fragment = ValueTypeRegistry().get("number").schema_fragment(spec, None)

    assert fragment["x-widget"] == "percent"
    assert fragment["x-scale"] == 100
    assert fragment["x-step"] == 0.01
    assert fragment["x-group"] == "sampling"
    assert fragment["default"] == 1.0
    # The step is a hint for the form, not a rule a stored value must meet.
    assert "multipleOf" not in fragment


def test_choice_uses_registry_options_when_the_model_lists_none():
    spec = make_parameter(
        "reasoning_effort",
        value_type="choice",
        control="select",
        default="low",
        options=("low", "medium", "high"),
    )

    fragment = ValueTypeRegistry().get("choice").schema_fragment(spec, make_model())

    assert fragment["enum"] == ["low", "medium", "high"]


@pytest.mark.parametrize(
    ("annotation", "expected"),
    [
        (bool | None, "boolean"),
        (int | None, "integer"),
        (float | None, "number"),
        (list[str] | None, "text_list"),
        (str | None, "text"),
        (Literal["low", "high"] | None, "choice"),
        (str | list[str] | None, "json"),
    ],
)
def test_draft_value_type_is_guessed_from_the_litellm_annotation(annotation, expected):
    assert ValueTypeRegistry().guess(annotation).name == expected
