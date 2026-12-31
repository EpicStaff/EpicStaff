"""Python code tools: what the endpoint stores, and what a copy keeps."""

import pytest

from tables.models import PythonCode
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import PythonCodeTool
from tools.services.copy_services.python_code_tool_copy_service import PythonCodeToolCopyService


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
def test_a_copy_cleans_a_legacy_description():
    tool = PythonCodeTool.objects.create(
        name="SourceTool",
        # Created past the serializer, like a row stored before descriptions were cleaned.
        description="control\x1bchars\x07here",
        variables=[],
        python_code=PythonCode.objects.create(code="def main(): pass"),
    )

    copied = PythonCodeToolCopyService().copy(tool).instance

    copied.refresh_from_db()
    assert copied.description == "controlcharshere"
