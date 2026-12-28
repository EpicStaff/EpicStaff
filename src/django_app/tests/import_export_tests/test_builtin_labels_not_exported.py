"""Exports never carry a built-in Tool label: the importing organization already has it."""

import pytest

from agents.models import AgentDefaultSurface, AgentDefinition, Surface, SurfacePlace, SurfacePythonTool, ToolMode
from rbac.models.enums import Permission, ResourceType
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models import TransferJob
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tests.api_tests.role_grant_clients import FULL_CRUD, client_with_grants
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.transfer_job_helpers import export_via_job
from tools.models import PythonCodeTool

EXPORT = int(Permission.EXPORT)


@pytest.fixture
def acme_client(acme, django_user_model):
    return client_with_grants(
        org=acme,
        django_user_model=django_user_model,
        email="builtin-labels-export@example.com",
        resource_permissions={
            ResourceType.AGENTS.value: FULL_CRUD | EXPORT,
            ResourceType.TOOLS.value: FULL_CRUD | EXPORT,
            ResourceType.SURFACES.value: FULL_CRUD,
            ResourceType.LLM_CONFIGS.value: FULL_CRUD,
        },
    )


@pytest.fixture
def built_in_labels(db) -> list[Label]:
    storage = Label.objects.create(name="Storage", org=None, scope=Label.Scope.TOOL)
    write = Label.objects.create(name="Write", parent=storage, org=None, scope=Label.Scope.TOOL)
    return [storage, write]


@pytest.fixture
def org_label(acme):
    return Label.objects.create(name="Billing", org=acme, scope=Label.Scope.TOOL)


@pytest.fixture
def built_in_tool(built_in_labels, org_label):
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    tool = PythonCodeTool.objects.create(
        name="File Create Tool", description="", python_code=code, org=None, built_in=True
    )
    tool.labels.set([built_in_labels[1], org_label])
    return tool


@pytest.fixture
def agent(acme, built_in_tool):
    agent = AgentDefinition.objects.create(org=acme, name="Archivist")
    surface = Surface.objects.create(org=acme, name="archivist-owned", owner_agent=agent)
    SurfacePythonTool.objects.create(surface=surface, python_tool=built_in_tool, mode=ToolMode.ALLOW)
    AgentDefaultSurface.objects.create(agent_definition=agent, surface=surface, place=SurfacePlace.ALL)
    return agent


def _exported_label_ids(data: dict) -> tuple[set[int], set[int]]:
    """The Label rows an export holds, and the label ids its tools point to."""
    label_rows = {row["id"] for row in data.get(EntityType.LABEL, [])}
    tool_labels = {label_id for row in data.get(EntityType.PYTHON_CODE_TOOL, []) for label_id in row["labels"]}
    return label_rows, tool_labels


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("url", "body"),
    [
        ("/api/agent-definitions/export-jobs/", lambda agent, tool: {"ids": [agent.id]}),
        ("/api/tools/export-jobs/", lambda agent, tool: {"python_code_tools": [tool.id], "mcp_tools": []}),
    ],
    ids=["agent", "tools"],
)
def test_an_org_export_holds_the_orgs_label_and_no_built_in_label(
    acme_client, agent, built_in_tool, org_label, url, body
):
    exported = export_via_job(acme_client, url, body(agent, built_in_tool))

    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    assert _exported_label_ids(exported.envelope) == ({org_label.id}, {org_label.id})


@pytest.mark.django_db
def test_an_export_without_an_organization_holds_no_built_in_label(built_in_tool, built_in_labels, org_label):
    result = ExportService(entity_registry).export_entities(
        EntityType.PYTHON_CODE_TOOL, [built_in_tool.id], policy=UNRESTRICTED_EXPORT_POLICY
    )

    assert _exported_label_ids(result.data) == ({org_label.id}, {org_label.id})
