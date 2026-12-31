"""Which venv the sandbox is asked for when code has none of its own.

Custom tools and Python nodes with no venv run in their organization's default venv,
and in the sandbox's own default (`venv_id` null) when the organization has none.
Built-in tools keep their system venv, and webhook trigger and decision table code,
which have no venv picker, keep the sandbox's default.

Sandbox ids (9001, 9002) are deliberately never equal to binding pks: sending the
binding pk would run the code in some other environment.
"""

import pytest
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import Organization

from tables.models import Graph, PythonCode, PythonNode
from tables.models.graph_models import WebhookTriggerNode
from tables.services.converter_service import ConverterService
from tables.services.run_python_code_service import RunPythonCodeService
from tools.models import PythonCodeTool

from .test_run_code_storage_credentials import gateway  # noqa: F401

DEFAULT_SANDBOX_ID = 9001
OWN_SANDBOX_ID = 9002


@pytest.fixture
def org(default_org):
    """The organization of `regular_user`, who runs the test runs."""
    return default_org


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org default venv payload other")


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="default-venv-payload", org=org)


def _set_default(org) -> SandboxVenvBinding:
    return SandboxVenvBinding.objects.create(
        org_id=org.id, resource_id=str(DEFAULT_SANDBOX_ID), is_default=True
    )


def _own_venv(org) -> SandboxVenvBinding:
    return SandboxVenvBinding.objects.create(org_id=org.id, resource_id=str(OWN_SANDBOX_ID))


def _code(venv=None) -> PythonCode:
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main", venv=venv)


def _tool(org, *, venv=None, built_in=False) -> PythonCodeTool:
    return PythonCodeTool.objects.create(
        name="default-venv-tool",
        description="tool",
        python_code=_code(venv),
        built_in=built_in,
        org=None if built_in else org,
    )


def _convert_tool(tool):
    return ConverterService().convert_python_code_tool_to_pydantic(tool).python_code


def _convert_python_node(node, graph):
    return ConverterService().convert_python_node_to_pydantic(node, graph_id=graph.pk).python_code


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("has_default", "has_own_venv", "expected_venv_id"),
    [
        pytest.param(True, False, DEFAULT_SANDBOX_ID, id="no-venv-follows-the-default"),
        pytest.param(False, False, None, id="no-venv-no-default-sandbox-default"),
        pytest.param(True, True, OWN_SANDBOX_ID, id="own-venv-wins"),
    ],
)
def test_custom_tool_code_runs_in_its_own_venv_else_the_default(
    org, has_default, has_own_venv, expected_venv_id
):
    if has_default:
        _set_default(org)
    tool = _tool(org, venv=_own_venv(org) if has_own_venv else None)

    python_code = _convert_tool(tool)

    assert python_code.venv_id == expected_venv_id
    assert python_code.system_venv is None


@pytest.mark.django_db
def test_custom_tool_code_ignores_the_default_of_another_organization(org, other_org):
    _set_default(other_org)

    assert _convert_tool(_tool(org)).venv_id is None


@pytest.mark.django_db
def test_a_built_in_tool_keeps_its_system_venv(org):
    _set_default(org)

    python_code = _convert_tool(_tool(org, built_in=True))

    assert python_code.venv_id is None
    assert python_code.system_venv == "builtin_tools"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("has_default", "has_own_venv", "expected_venv_id"),
    [
        pytest.param(True, False, DEFAULT_SANDBOX_ID, id="no-venv-follows-the-default"),
        pytest.param(False, False, None, id="no-venv-no-default-sandbox-default"),
        pytest.param(True, True, OWN_SANDBOX_ID, id="own-venv-wins"),
    ],
)
def test_python_node_code_runs_in_its_own_venv_else_the_default(
    org, graph, has_default, has_own_venv, expected_venv_id
):
    if has_default:
        _set_default(org)
    node = PythonNode.objects.create(
        graph=graph, python_code=_code(_own_venv(org) if has_own_venv else None)
    )

    assert _convert_python_node(node, graph).venv_id == expected_venv_id


@pytest.mark.django_db
def test_webhook_trigger_code_stays_on_the_sandbox_default(org, graph):
    """Decision table code goes through the same code slot as webhook trigger code."""
    _set_default(org)
    node = WebhookTriggerNode.objects.create(graph=graph, node_name="webhook_entry", python_code=_code())

    data = ConverterService().convert_webhook_trigger_node_to_pydantic(node, graph_id=graph.pk)

    assert data.python_code.venv_id is None


@pytest.mark.django_db
def test_a_test_run_of_custom_tool_code_uses_the_default(
    org, regular_user, sandbox_intake, gateway  # noqa: F811
):
    """`gateway` stands in for the storage backend: a tool's test run always gets a scratch folder."""
    _set_default(org)
    tool = _tool(org)

    RunPythonCodeService().run_code(
        python_code_id=tool.python_code_id,
        varaibles={},
        organization_id=org.id,
        user=regular_user,
    )

    (body,) = sandbox_intake.bodies
    assert body["venv_id"] == DEFAULT_SANDBOX_ID


@pytest.mark.django_db
def test_a_test_run_of_code_no_custom_tool_owns_keeps_the_sandbox_default(
    org, regular_user, sandbox_intake
):
    _set_default(org)
    python_code = _code()

    RunPythonCodeService().run_code(
        python_code_id=python_code.pk,
        varaibles={},
        organization_id=org.id,
        user=regular_user,
    )

    (body,) = sandbox_intake.bodies
    assert body["venv_id"] is None
