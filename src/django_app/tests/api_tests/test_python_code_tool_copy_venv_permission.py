"""Copying a built-in tool with libraries creates a venv, so it needs CREATE on venvs."""

import pytest

from proxies.sandbox.models import SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType
from tables.models import PythonCode
from tables.models.python_models import PythonCodeTool
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.services_tests.test_python_code_tool_copy_venv import sandbox  # noqa: F401

LIBRARIES = [{"name": "sqlparse", "specification": "==0.6.0"}]
# Copying needs Export on the source tool.
TOOLS_ONLY = {ResourceType.TOOLS: Permission.READ | Permission.CREATE | Permission.EXPORT}


def _tool(name: str, *, built_in: bool, libraries=(), org=None) -> PythonCodeTool:
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main", global_kwargs={})
    return PythonCodeTool.objects.create(
        name=name,
        description="",
        variables=[],
        python_code=code,
        built_in=built_in,
        libraries=list(libraries),
        org=org,
    )


def _copy(client, tool: PythonCodeTool, org):
    return client.post(
        f"/api/python-code-tool/{tool.pk}/copy/",
        {},
        format="json",
        HTTP_X_ORGANIZATION_ID=str(org.pk),
    )


@pytest.mark.django_db
def test_copying_a_built_in_tool_with_libraries_without_venv_create_is_refused_and_writes_nothing(
    sandbox, client_as, custom_role_user, acme
):
    user = custom_role_user(acme, "tools-only@example.com", TOOLS_ONLY)
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)

    response = _copy(client_as(user), source, acme)

    assert response.status_code == 403
    assert response.json()["code"] == "built_in_tool_copy_requires_venv_create_permission"
    assert not PythonCodeTool.objects.filter(org=acme).exists()
    assert not SandboxVenvBinding.objects.filter(org=acme).exists()
    assert sandbox.venvs == {}


@pytest.mark.django_db
def test_a_built_in_tool_without_libraries_is_copied_without_venv_create(
    sandbox, client_as, custom_role_user, acme
):
    user = custom_role_user(acme, "tools-only@example.com", TOOLS_ONLY)
    source = _tool("Probe Sleep Tool", built_in=True)

    response = _copy(client_as(user), source, acme)

    assert response.status_code == 201
    assert PythonCodeTool.objects.get(pk=response.json()["id"]).python_code.venv_id is None


@pytest.mark.django_db
def test_a_custom_tool_is_copied_without_venv_create(sandbox, client_as, custom_role_user, acme):
    user = custom_role_user(acme, "tools-only@example.com", TOOLS_ONLY)
    source = _tool("Probe Custom Tool", built_in=False, libraries=LIBRARIES, org=acme)

    response = _copy(client_as(user), source, acme)

    assert response.status_code == 201
    assert sandbox.venvs == {}


@pytest.mark.django_db
def test_a_member_copies_a_built_in_tool_into_a_venv_of_the_active_org(
    sandbox, client_as, member_only, acme
):
    source = _tool("Probe Search Tool", built_in=True, libraries=LIBRARIES)

    response = _copy(client_as(member_only), source, acme)

    assert response.status_code == 201
    copied = PythonCodeTool.objects.get(pk=response.json()["id"])
    assert copied.org_id == acme.pk
    assert copied.python_code.venv.org_id == acme.pk
    assert sandbox.venvs[int(copied.python_code.venv.resource_id)]["libs"] == LIBRARIES
