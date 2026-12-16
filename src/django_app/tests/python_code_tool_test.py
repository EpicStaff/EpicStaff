"""Python code tools: what the tool and config endpoints store, and what a copy keeps."""

import pytest

from tables.models import PythonCode, PythonCodeTool, PythonCodeToolConfig
from tables.services.copy_services.python_code_tool_copy_service import (
    PythonCodeToolCopyService,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def client(client_as, admin_acme, acme):
    api_client = client_as(admin_acme)
    api_client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return api_client


@pytest.mark.django_db
def test_a_created_tool_stores_its_description_without_control_characters_and_capped(client):
    response = client.post(
        "/api/python-code-tool/",
        {
            "name": "ControlCharTool",
            "description": "\x1b[2J\x07" + "a" * 1030,
            "python_code": {"code": "def main(): pass", "entrypoint": "main"},
        },
        format="json",
    )

    assert response.status_code == 201, response.data
    assert PythonCodeTool.objects.get(pk=response.data["id"]).description == "[2J" + "a" * 1021


@pytest.mark.django_db
def test_a_copy_keeps_the_storage_switch_and_cleans_a_legacy_description():
    tool = PythonCodeTool.objects.create(
        name="SourceTool",
        # Created past the serializer, like a row stored before descriptions were cleaned.
        description="control\x1bchars\x07here",
        variables=[],
        python_code=PythonCode.objects.create(code="def main(): pass"),
        use_storage=True,
    )

    copied = PythonCodeToolCopyService().copy(tool).instance

    copied.refresh_from_db()
    assert (copied.use_storage, copied.description) == (True, "controlcharshere")


VARIABLES = [
    {"name": "arg1", "type": "string", "input_type": "user_input", "required": True},
    {"name": "arg2", "type": "integer", "input_type": "user_input", "required": False},
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("configuration", "status_code", "stored"),
    [
        ({"arg1": "value1", "arg2": "10"}, 201, {"arg1": "value1", "arg2": 10}),
        ({"arg1": "value1", "arg2": "not_a_number"}, 400, None),
    ],
    ids=["cast-to-declared-types", "uncastable-refused"],
)
def test_a_config_is_validated_against_the_tools_variables(client, acme, configuration, status_code, stored):
    tool = PythonCodeTool.objects.create(
        name="Tool1",
        description="desc",
        python_code=PythonCode.objects.create(code="def main(): pass"),
        org=acme,
        variables=VARIABLES,
    )

    response = client.post(
        "/api/python-code-tool-configs/",
        {"name": "config1", "tool": tool.pk, "configuration": configuration},
        format="json",
    )

    assert response.status_code == status_code, response.data
    configs = PythonCodeToolConfig.objects.filter(tool=tool)
    assert [config.configuration for config in configs] == ([stored] if stored else [])
