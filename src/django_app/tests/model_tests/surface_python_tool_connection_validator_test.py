from __future__ import annotations

import pytest

from agents.exceptions import SurfaceValidationError
from agents.validators.surface_validator import SurfaceValidator, agent_tool_name
from rbac.models import Organization
from tables.models.python_models import PythonCode
from tools.models import PythonCodeTool


def _variable(name, input_type="user_input", required=True, default_value=None):
    return {
        "name": name,
        "type": "string",
        "input_type": input_type,
        "required": required,
        "default_value": default_value,
        "description": "",
    }


@pytest.fixture
def org(db):
    return Organization.objects.create(name="connection-validator-org")


@pytest.fixture
def database_tool(org):
    return PythonCodeTool.objects.create(
        org=org,
        name="Database Search",
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        variables=[
            _variable("db_uri"),
            _variable("read_only", required=False, default_value=True),
            _variable("timeout", input_type="mixed"),
            _variable("query", input_type="agent_input"),
        ],
    )


def _errors(items):
    with pytest.raises(SurfaceValidationError) as raised:
        SurfaceValidator.validate_python_tools(items)
    return raised.value.detail["python_tools"]


@pytest.mark.django_db
class TestConnectionSettings:
    def test_allowed_connection_with_its_required_settings_is_valid(self, database_tool):
        SurfaceValidator.validate_python_tools(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "settings": {"db_uri": "epicstaff_secret(prod_db)", "timeout": "5"},
                }
            ]
        )

    def test_required_user_input_without_default_must_be_set(self, database_tool):
        errors = _errors([{"python_tool": database_tool, "mode": "allow", "settings": {}}])

        assert "db_uri" in str(errors[0]["settings"])

    def test_empty_string_does_not_set_a_required_setting(self, database_tool):
        errors = _errors(
            [{"python_tool": database_tool, "mode": "allow", "settings": {"db_uri": ""}}]
        )

        assert "db_uri" in str(errors[0]["settings"])

    def test_agent_input_and_unknown_keys_are_rejected(self, database_tool):
        errors = _errors(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "settings": {"db_uri": "postgres://", "query": "x", "unknown": 1},
                }
            ]
        )

        assert "['query', 'unknown']" in str(errors[0]["settings"])

    def test_marker_inside_a_top_level_string_is_valid(self, database_tool):
        SurfaceValidator.validate_python_tools(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "settings": {"db_uri": "postgres://reader:epicstaff_secret(db_pw)@db/app"},
                }
            ]
        )

    def test_marker_nested_in_a_structure_is_rejected(self, database_tool):
        errors = _errors(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "settings": {
                        "db_uri": "postgres://",
                        "timeout": {"value": "epicstaff_secret(db_pw)"},
                    },
                }
            ]
        )

        assert "timeout" in str(errors[0]["settings"])

    def test_denied_tool_has_nothing_to_configure(self, database_tool):
        errors = _errors(
            [
                {
                    "python_tool": database_tool,
                    "mode": "deny",
                    "name": "blocked",
                    "settings": {"db_uri": "postgres://"},
                }
            ]
        )

        assert set(errors[0]) == {"name", "settings"}

    def test_denied_tool_needs_no_required_settings(self, database_tool):
        SurfaceValidator.validate_python_tools([{"python_tool": database_tool, "mode": "deny"}])


@pytest.fixture
def schema_shaped_tool(org):
    """A tool holding an args JSON schema instead of a list of variables, as an API
    create or an import of an old export can leave it."""
    return PythonCodeTool.objects.create(
        org=org,
        name="Schema Shaped",
        description="test",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        variables={"properties": {"text": {"type": "string"}}, "required": ["text"]},
    )


@pytest.mark.django_db
class TestToolWhoseVariablesAreNotAList:
    def test_connection_without_settings_is_valid(self, schema_shaped_tool):
        SurfaceValidator.validate_python_tools(
            [{"python_tool": schema_shaped_tool, "mode": "allow", "settings": {}}]
        )

    def test_the_tool_declares_no_settings(self, schema_shaped_tool):
        errors = _errors(
            [{"python_tool": schema_shaped_tool, "mode": "allow", "settings": {"text": "x"}}]
        )

        assert "text" in str(errors[0]["settings"])


@pytest.mark.django_db
class TestConnectionNames:
    def test_same_tool_twice_without_names_is_rejected(self, database_tool):
        item = {"python_tool": database_tool, "mode": "allow", "settings": {"db_uri": "x"}}

        errors = _errors([item, dict(item)])

        assert list(errors) == [1]
        assert "Database_Search" in str(errors[1]["name"])

    def test_same_tool_twice_with_own_names_is_valid(self, database_tool):
        SurfaceValidator.validate_python_tools(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "name": "production_db",
                    "settings": {"db_uri": "x"},
                },
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "name": "staging_db",
                    "settings": {"db_uri": "y"},
                },
            ]
        )

    def test_names_equal_after_normalization_are_rejected(self, database_tool):
        errors = _errors(
            [
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "name": "prod db",
                    "settings": {"db_uri": "x"},
                },
                {
                    "python_tool": database_tool,
                    "mode": "allow",
                    "name": "prod_db",
                    "settings": {"db_uri": "y"},
                },
            ]
        )

        assert "prod_db" in str(errors[1]["name"])

    def test_denied_rows_do_not_take_a_name(self, org, database_tool):
        # Another tool whose name reaches the agent as the same "Database_Search".
        other_tool = PythonCodeTool.objects.create(
            org=org,
            name="Database_Search",
            description="same agent name, another tool",
            python_code=PythonCode.objects.create(code="def main(): pass"),
        )

        SurfaceValidator.validate_python_tools(
            [
                {"python_tool": other_tool, "mode": "deny"},
                {"python_tool": database_tool, "mode": "allow", "settings": {"db_uri": "x"}},
            ]
        )


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Database Search", "Database_Search"),
        ("  prod-db  ", "prod-db"),
        ("БД", "tool"),
        ("x" * 70, "x" * 64),
    ],
)
def test_agent_tool_name_matches_the_agent_service(name, expected):
    assert agent_tool_name(name) == expected
