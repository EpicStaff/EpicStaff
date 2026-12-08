"""
Tests for the migrate_to_variables data migration (0170).

Uses fake models instead of MigrationExecutor because PythonCodeToolConfigField
no longer exists in the schema after the migration was applied.
"""

import importlib
from types import SimpleNamespace

import pytest

migrate_to_variables = importlib.import_module(
    "tables.migrations.0170_pythoncodetool_variables_drop_args_schema"
).migrate_to_variables

# The migration never touches the ORM here, but tests/conftest.py has an autouse
# fixture that queries the database; without the marker it would read the dev DB.
pytestmark = pytest.mark.django_db


class _FakeTool:
    def __init__(self, args_schema=None):
        self.args_schema = args_schema
        self.variables = None
        self.saved = None

    def save(self, update_fields):
        self.saved = {field: getattr(self, field) for field in update_fields}


def _config_field(name, data_type, required=False, description=""):
    return SimpleNamespace(
        name=name, data_type=data_type, required=required, description=description
    )


def _run_migration(tools, config_fields_by_tool=None):
    config_fields_by_tool = config_fields_by_tool or {}
    models = {
        "PythonCodeTool": SimpleNamespace(
            objects=SimpleNamespace(all=lambda: tools)
        ),
        "PythonCodeToolConfigField": SimpleNamespace(
            objects=SimpleNamespace(
                filter=lambda tool: config_fields_by_tool.get(tool, [])
            )
        ),
    }
    apps = SimpleNamespace(get_model=lambda app_label, name: models[name])
    migrate_to_variables(apps, schema_editor=None)


def test_args_schema_and_config_fields_become_saved_variables():
    tool = _FakeTool(
        args_schema={
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "limit": {"type": "integer", "description": "Max", "default": 10},
            },
            "required": ["query"],
        }
    )
    empty_tool = _FakeTool(args_schema=None)
    fields = [
        _config_field("api_key", "string", required=True, description="API key"),
        _config_field("timeout", "integer"),
    ]

    _run_migration([tool, empty_tool], {tool: fields})

    assert tool.saved == {
        "variables": [
            {
                "name": "query",
                "input_type": "agent_input",
                "required": True,
                "type": "string",
                "description": "Search query",
                "default_value": None,
            },
            {
                "name": "limit",
                "input_type": "agent_input",
                "required": False,
                "type": "number",
                "description": "Max",
                "default_value": 10,
            },
            {
                "name": "api_key",
                "type": "string",
                "description": "API key",
                "default_value": None,
                "input_type": "user_input",
                "required": True,
            },
            {
                "name": "timeout",
                "type": "number",
                "description": "",
                "default_value": None,
                "input_type": "user_input",
                "required": False,
            },
        ]
    }
    assert empty_tool.saved == {"variables": []}


def test_nested_object_array_and_nullable_schema_are_converted():
    tool = _FakeTool(
        args_schema={
            "properties": {
                "person": {
                    "type": "object",
                    "properties": {"age": {"type": ["integer", "null"]}},
                    "required": ["age"],
                },
                "tags": {"type": "array", "items": {"type": "string"}},
            },
        }
    )

    _run_migration([tool])

    assert tool.saved["variables"] == [
        {
            "name": "person",
            "input_type": "agent_input",
            "required": False,
            "type": "object",
            "description": "",
            "default_value": None,
            "properties": {
                "age": {"type": "number", "description": "", "default_value": None}
            },
            "required_properties": ["age"],
        },
        {
            "name": "tags",
            "input_type": "agent_input",
            "required": False,
            "type": "array",
            "description": "",
            "default_value": None,
            "item": {"type": "string", "description": "", "default_value": None},
        },
    ]


@pytest.mark.parametrize(
    "data_type, expected_type",
    [
        ("llm_config", "number"),
        ("boolean", "boolean"),
        ("unknown_type", "string"),
    ],
)
def test_config_field_data_type_maps_to_variable_type(data_type, expected_type):
    tool = _FakeTool()

    _run_migration([tool], {tool: [_config_field("x", data_type)]})

    assert tool.saved["variables"][0]["type"] == expected_type
