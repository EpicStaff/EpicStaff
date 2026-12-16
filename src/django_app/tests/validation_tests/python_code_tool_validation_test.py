import pytest

from tables.exceptions import PythonCodeToolConfigSerializerError
from tables.models.python_models import PythonCodeTool
from tables.validators.python_code_tool_config_validator import (
    PythonCodeToolConfigValidator,
)

# Nothing below queries the ORM. But tests/conftest.py has an autouse
# `heal_builtin_roles` fixture that queries the Role table before every db test, and
# without a test that pulls in the `db` fixture, pytest-django never swaps the
# connection to the test database, so that query would hit the real dev database.
pytestmark = pytest.mark.django_db


def variable(name, var_type="string", input_type="user_input", required=True, **schema):
    return {"name": name, "type": var_type, "input_type": input_type, "required": required, **schema}


SETTINGS = variable(
    "settings", "object",
    properties={"api_key": {"type": "string"}, "timeout": {"type": "integer"}},
    required_properties=["api_key"],
)
DEEP_CONFIG = variable(
    "config", "object",
    properties={"db": {"type": "object", "properties": {"port": {"type": "integer"}}, "required": ["port"]}},
    required_properties=["db"],
)


def validate(variables, configuration, **options):
    tool = PythonCodeTool(variables=variables)
    return PythonCodeToolConfigValidator(**options).validate("tool", tool, configuration)


@pytest.mark.parametrize(
    ("variables", "configuration", "expected"),
    [
        ([], {"random_extra_field": "ignored"}, {}),
        ([variable("limit", "integer", "mixed", required=False)], {"limit": 5}, {"limit": 5}),
        ([variable("field", "integer")], {"field": "10"}, {"field": 10}),
        ([variable("field", "number")], {"field": "10.5"}, {"field": 10.5}),
        ([variable("field", "string")], {"field": 123}, {"field": "123"}),
        ([variable("field", "boolean")], {"field": False}, {"field": False}),
        ([DEEP_CONFIG], {"config": {"db": {"port": "5432"}}}, {"config": {"db": {"port": 5432}}}),
        # An args JSON schema stored instead of a list declares no variables.
        ({"properties": {"text": {"type": "string"}}, "required": ["text"]}, {"text": "x"}, {}),
    ],
    ids=[
        "extra-field-dropped", "mixed-input", "integer-from-string", "number-from-string",
        "string-from-int", "false-kept", "nested-object-cast", "variables-not-a-list",
    ],
)
def test_a_valid_configuration_is_cast_to_the_declared_types(variables, configuration, expected):
    assert validate(variables, configuration) == expected


def test_missing_required_fields_can_be_left_for_later():
    """Drafts may be saved before every required field is filled in."""
    result = validate(
        [variable("api_key"), variable("count", "integer")], {}, validate_missing_required_fields=False
    )

    assert result == {"api_key": None, "count": None}


@pytest.mark.parametrize(
    ("variables", "configuration"),
    [
        ([], [1, 2, 3]),
        ([variable("api_key")], {}),
        ([variable("query", input_type="agent_input")], {"query": "something"}),
        ([variable("max_tokens", "integer")], {"max_tokens": "not_a_number"}),
        ([SETTINGS], {"settings": {}}),
    ],
    ids=["not-an-object", "missing-required", "agent-input-set-by-user", "uncastable", "nested-missing-required"],
)
def test_an_invalid_configuration_is_rejected(variables, configuration):
    with pytest.raises(PythonCodeToolConfigSerializerError):
        validate(variables, configuration)
