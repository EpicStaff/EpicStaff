"""Version 9 drops a python tool's configs, which a tool connection's settings replaced.

A version 8 file may still carry them under `python_code_tool_config`. The tool itself
imports as before; the configs are ignored, whatever shape they are in. An export no
longer writes the key.
"""

import copy

import pytest

from import_export.preparation import convert_to_current_version
from tables.models.python_models import PythonCode
from tests.helpers import data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.transfer_job_helpers import export_via_job
from tools.models import PythonCodeTool

CONFIGS = [{"name": "production", "configuration": {"api_key": "sk-old-config"}}]
VARIABLES = [
    {
        "name": "api_key",
        "type": "string",
        "description": "Key of the weather API",
        "default_value": None,
        "input_type": "user_input",
        "required": True,
    }
]
TOOL = {
    "id": 11,
    "name": "Weather",
    "description": "Tells the weather",
    "variables": VARIABLES,
    "python_code": {"id": 21, "code": "def main(): return api_key", "entrypoint": "main", "global_kwargs": {}},
    "built_in": False,
    "labels": [],
}


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.mark.parametrize(
    ("version_8", "version_9"),
    [
        (
            {"PythonCodeTool": [{**TOOL, "python_code_tool_config": CONFIGS}, {**TOOL, "id": 12}]},
            {"PythonCodeTool": [TOOL, {**TOOL, "id": 12}]},
        ),
        ({"MCPTool": [{"id": 31, "name": "Search"}]}, {"MCPTool": [{"id": 31, "name": "Search"}]}),
    ],
    ids=["tools-with-and-without-configs", "no-python-tools"],
)
def test_a_version_8_file_loses_only_the_tool_configs(version_8, version_9):
    converted = convert_to_current_version({"version": 8, **copy.deepcopy(version_8)})

    version = converted.pop("version")
    assert converted == version_9
    assert version >= 9


@pytest.mark.django_db
@pytest.mark.parametrize("configs", [CONFIGS, "not a list"], ids=["valid", "malformed"])
def test_a_version_8_tool_file_with_configs_imports_its_tool(client, acme, configs):
    file = data_to_json_file(
        data={
            "main_entity": "PythonCodeTool",
            "version": 8,
            "PythonCodeTool": [{**TOOL, "python_code_tool_config": configs}],
        },
        filename="tool.json",
    )

    response = client.post("/api/python-code-tool/import/", {"file": file}, format="multipart")

    assert response.status_code == 200, response.content
    tool = PythonCodeTool.objects.get(org=acme)
    assert (tool.name, tool.python_code.code, tool.variables) == (
        "Weather",
        "def main(): return api_key",
        VARIABLES,
    )


@pytest.mark.django_db
def test_an_exported_tool_carries_no_configs(client, acme):
    tools = [
        PythonCodeTool.objects.create(
            name=name,
            description="d",
            python_code=PythonCode.objects.create(code="def main(): return 1", entrypoint="main"),
            built_in=org is None,
            org=org,
        )
        for name, org in (("Custom", acme), ("Built-in", None))
    ]

    exported = export_via_job(
        client, "/api/python-code-tool/export-jobs/", {"ids": [tool.id for tool in tools]}
    )

    entries = {entry["name"]: entry for entry in exported.envelope["PythonCodeTool"]}
    assert set(entries) == {"Custom", "Built-in"}
    assert [name for name, entry in entries.items() if "python_code_tool_config" in entry] == []
