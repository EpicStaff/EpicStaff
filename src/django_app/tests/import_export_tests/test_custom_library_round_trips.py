"""A custom library travels on every export and import path a venv travels on.

Each case exports from `beta`, where the library lives, through the real export job,
and imports into `acme`, where it does not, through the real import entry point: the
synchronous endpoint, the import job, or partial import into a flow. Afterwards `acme`
must hold the library with the carried wheel and a venv that installs it. The sandbox
is the external boundary and the only thing replaced.
"""

import pytest
from agents.models import (
    AgentDefaultSurface,
    AgentDefinition,
    Surface,
    SurfacePlace,
    SurfacePythonTool,
    ToolMode,
)
from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType

from tables.import_export.enums import EntityType
from tables.import_export.schemas import ImportSettings
from tables.models import ClassificationDecisionTableNode, Graph, PythonCode, PythonNode
from tables.models.transfer_job_models import TransferJob
from tables.services.transfer_jobs.archive_store import TransferArchiveStore
from tables.services.transfer_jobs.job_service import TransferJobService
from tables.services.transfer_jobs.runner import TransferJobRunner
from tests.api_tests.role_grant_clients import FULL_CRUD, client_with_grants
from tests.import_export_tests.test_custom_library_export import custom_venv, tool_on
from tests.import_export_tests.venv_fakes import upstream_library, upstream_wheel
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_backend_fake import FakeStorageBackend
from tests.transfer_job_helpers import FinishedExport, export_via_job

pytestmark = pytest.mark.django_db

EXPORT = int(Permission.EXPORT)
CARRIED_LIBRARY = {"name": "acme-core", "specification": ">=1.0", "is_custom": True}


@pytest.fixture(autouse=True)
def no_queue(monkeypatch):
    # Jobs are run by hand here.
    from tables.services.transfer_jobs import job_service

    monkeypatch.setattr(job_service, "enqueue_transfer_job", lambda job: None)


@pytest.fixture
def beta_client(beta, django_user_model):
    return client_with_grants(
        org=beta,
        django_user_model=django_user_model,
        email="custom-library-trips@example.com",
        resource_permissions={
            ResourceType.FLOWS.value: FULL_CRUD | EXPORT,
            ResourceType.TOOLS.value: FULL_CRUD | EXPORT,
            ResourceType.AGENTS.value: FULL_CRUD | EXPORT,
            ResourceType.SURFACES.value: FULL_CRUD,
            ResourceType.LLM_CONFIGS.value: FULL_CRUD,
            ResourceType.VENVS.value: int(Permission.READ) | EXPORT,
            # An export carries custom library packages only for a reader of them.
            ResourceType.CUSTOM_LIBRARIES.value: int(Permission.READ) | EXPORT,
        },
    )


@pytest.fixture
def acme_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def beta_venv(beta, sandbox, library_sandbox):
    """A venv of `beta` installing its custom library `acme-core` 1.0."""
    upstream_library(library_sandbox, beta, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    return custom_venv(sandbox, beta, venv_id=4711)


@pytest.fixture
def beta_flow(beta):
    return Graph.objects.create(name="Beta flow", metadata={"nodes": [], "edges": []}, org=beta)


@pytest.fixture
def acme_flow(acme):
    return Graph.objects.create(name="Acme flow", metadata={"nodes": [], "edges": []}, org=acme)


@pytest.fixture
def beta_python_node(beta_flow, beta_venv):
    return PythonNode.objects.create(
        graph=beta_flow,
        python_code=PythonCode.objects.create(code="# uses acme-core", venv=beta_venv),
        node_name="py",
    )


@pytest.fixture
def beta_agent(beta, beta_venv):
    """An agent whose own surface allows a tool running in `beta_venv`."""
    agent = AgentDefinition.objects.create(org=beta, name="Order clerk")
    owned = Surface.objects.create(
        org=beta, name="clerk-owned", instructions="owned", owner_agent=agent
    )
    SurfacePythonTool.objects.create(
        surface=owned, python_tool=tool_on(beta, beta_venv), mode=ToolMode.ALLOW
    )
    AgentDefaultSurface.objects.create(agent_definition=agent, surface=owned, place=SurfacePlace.ALL)
    return agent


def _export(client, url: str, body: dict) -> FinishedExport:
    exported = export_via_job(client, url, body)
    assert exported.job.status == TransferJob.Status.COMPLETED, exported.job.error
    return exported


def _import_sync(client, url: str, exported: FinishedExport):
    response = client.post(url, {"file": exported.upload()}, format="multipart")
    assert response.status_code == 200, response.content


def _import_job(exported: FinishedExport, entity_type, org, importer, tmp_path) -> None:
    path = tmp_path / "export.zip"
    path.write_bytes(exported.archive)
    store = TransferArchiveStore(backend=FakeStorageBackend())
    job = TransferJobService().start_import(
        user=importer,
        org_id=org.id,
        entity_type=entity_type,
        settings=ImportSettings(),
        archive_path=str(path),
        store=store,
    )
    TransferJobRunner(store=store).run(job.id)
    job.refresh_from_db()
    assert job.status == TransferJob.Status.COMPLETED, job.error


def _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox) -> None:
    [library_binding] = SandboxCustomLibraryBinding.objects.filter(org_id=acme.id)
    wheels = library_sandbox.wheels[int(library_binding.resource_id)]
    assert [wheel["content"] for wheel in wheels] == [b"wheel 77 1.0"]
    acme_libraries = [
        library
        for binding in SandboxVenvBinding.objects.filter(org_id=acme.id)
        for library in sandbox.venvs[int(binding.resource_id)]["libs"]
    ]
    assert CARRIED_LIBRARY in acme_libraries


def test_flow_round_trip_sync(
    beta_client, acme_client, acme, beta_flow, beta_python_node, sandbox, library_sandbox
):
    exported = _export(
        beta_client, "/api/graphs/export-jobs/", {"ids": [beta_flow.id], "include_knowledge": False}
    )

    _import_sync(acme_client, "/api/graphs/import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_flow_round_trip_job(
    beta_client, admin_acme, acme, beta_flow, beta_python_node, sandbox, library_sandbox, tmp_path
):
    exported = _export(
        beta_client, "/api/graphs/export-jobs/", {"ids": [beta_flow.id], "include_knowledge": False}
    )

    _import_job(exported, EntityType.GRAPH, acme, admin_acme, tmp_path)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_tool_round_trip(beta_client, acme_client, acme, beta, beta_venv, sandbox, library_sandbox):
    tool = tool_on(beta, beta_venv)
    exported = _export(beta_client, "/api/python-code-tool/export-jobs/", {"ids": [tool.id]})

    _import_sync(acme_client, "/api/python-code-tool/import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_agent_round_trip_sync(
    beta_client, acme_client, acme, beta_agent, sandbox, library_sandbox
):
    exported = _export(
        beta_client,
        "/api/agent-definitions/export-jobs/",
        {"ids": [beta_agent.id], "include_knowledge": False},
    )

    _import_sync(acme_client, "/api/agent-definitions/import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_agent_round_trip_job(
    beta_client, admin_acme, acme, beta_agent, sandbox, library_sandbox, tmp_path
):
    exported = _export(
        beta_client,
        "/api/agent-definitions/export-jobs/",
        {"ids": [beta_agent.id], "include_knowledge": False},
    )

    _import_job(exported, EntityType.AGENT_DEFINITION, acme, admin_acme, tmp_path)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_flow_nodes_round_trip(
    beta_client, acme_client, acme, beta_flow, beta_python_node, acme_flow, sandbox, library_sandbox
):
    exported = _export(
        beta_client,
        f"/api/graphs/{beta_flow.id}/partial-export-jobs/",
        {"python_node_list": [beta_python_node.id]},
    )

    _import_sync(acme_client, f"/api/graphs/{acme_flow.id}/partial-import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_decision_table_node_round_trip(
    beta_client, acme_client, acme, beta_flow, beta_venv, acme_flow, sandbox, library_sandbox
):
    node = ClassificationDecisionTableNode.objects.create(
        graph=beta_flow,
        node_name="Router",
        pre_python_code=PythonCode.objects.create(code="# uses acme-core", venv=beta_venv),
    )
    exported = _export(
        beta_client,
        "/api/classification-decision-table-node/export-jobs/",
        {"ids": [node.id], "export_format": "json"},
    )

    _import_sync(acme_client, f"/api/graphs/{acme_flow.id}/partial-import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_venv_round_trip(beta_client, acme_client, acme, beta_venv, sandbox, library_sandbox):
    exported = _export(beta_client, "/api/venvs/export-jobs/", {"ids": [beta_venv.id]})

    _import_sync(acme_client, "/api/venvs/import/", exported)

    _assert_acme_installs_the_carried_library(acme, sandbox, library_sandbox)


def test_custom_library_round_trip_carries_every_built_version(
    beta_client, acme_client, acme, beta, library_sandbox
):
    library = upstream_library(library_sandbox, beta, library_id=77)
    upstream_wheel(library_sandbox, 77, "1.0", wheel_id=501)
    upstream_wheel(library_sandbox, 77, "2.0", wheel_id=502)
    upstream_wheel(library_sandbox, 77, "3.0", status="failed", wheel_id=503)
    exported = _export(beta_client, "/api/custom-libraries/export-jobs/", {"ids": [library.id]})

    _import_sync(acme_client, "/api/custom-libraries/import/", exported)

    [acme_library] = SandboxCustomLibraryBinding.objects.filter(org_id=acme.id)
    wheels = library_sandbox.wheels[int(acme_library.resource_id)]
    assert sorted(wheel["content"] for wheel in wheels) == [b"wheel 77 1.0", b"wheel 77 2.0"]
