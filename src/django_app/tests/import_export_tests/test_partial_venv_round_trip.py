"""Partial export-import cycle for nodes with custom virtual environments.

A node exported from one org with a custom venv imports into another org with a new
venv binding there holding the same libraries. Re-importing the same file reuses that
environment instead of creating a duplicate, and an importer who may not create venvs is
refused before the sandbox is asked for one.
"""

import json

import pytest
from django.urls import reverse
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models.enums import Permission, ResourceType

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import Graph, PythonCode, PythonNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.import_export_tests.venv_fakes import upstream_venv
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIBRARIES = [
    {"name": "pandas", "specification": ">=2.0"},
    {"name": "numpy", "specification": ">=1.24"},
]


@pytest.fixture
def export_data(acme, sandbox):
    source_graph = Graph.objects.create(name="source-flow", org=acme)
    binding = upstream_venv(sandbox, acme, name="data-processor", libs=LIBRARIES, venv_id=4711)
    node = PythonNode.objects.create(
        graph=source_graph,
        node_name="processor",
        python_code=PythonCode.objects.create(
            code="def main(): return 1", entrypoint="main", venv=binding
        ),
    )
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(EntityType.PYTHON_NODE, node.id)],
        org_id=acme.id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


def _import_venv_id(export_data, org, user=None, target_name="target-flow"):
    target_graph = Graph.objects.create(name=target_name, org=org)
    result = PartialImportService(entity_registry).import_data(
        export_data, target_graph, org_id=org.id, user=user
    )
    [imported_node] = result.content["python_node_list"]
    return imported_node["python_code"]["venv_id"]


@pytest.mark.django_db
def test_node_imported_into_another_org_gets_its_own_venv_with_the_same_libraries(
    beta, sandbox, export_data
):
    venv_id = _import_venv_id(export_data, beta)

    binding = SandboxVenvBinding.objects.get(pk=venv_id)
    assert binding.org_id == beta.id
    venv = sandbox.venvs[int(binding.resource_id)]
    assert venv["name"] == "data-processor"
    assert sorted(
        (library["name"], library["specification"]) for library in venv["libs"]
    ) == [("numpy", ">=1.24"), ("pandas", ">=2.0")]


@pytest.mark.django_db
def test_reimporting_the_same_file_reuses_the_venv(beta, sandbox, export_data, regular_user):
    first_venv_id = _import_venv_id(export_data, beta, regular_user)
    bindings_after_first = SandboxVenvBinding.objects.filter(org_id=beta.id).count()

    second_venv_id = _import_venv_id(export_data, beta, regular_user, target_name="target-flow-2")

    assert second_venv_id == first_venv_id
    assert SandboxVenvBinding.objects.filter(org_id=beta.id).count() == bindings_after_first


@pytest.mark.django_db
def test_import_without_create_on_venvs_is_refused_before_the_sandbox_is_asked_to_create(
    beta, sandbox, export_data, client_as, custom_role_user
):
    target_graph = Graph.objects.create(name="target-flow", org=beta)
    # Enough for the endpoint itself, which asks for flows UPDATE.
    importer = custom_role_user(
        beta,
        "flows-only-partial-importer@example.com",
        {ResourceType.FLOWS: Permission.READ | Permission.UPDATE},
    )
    client = client_as(importer)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = client.post(
        reverse("graphs-partial-import", args=[target_graph.id]),
        {"file": data_to_json_file(data=export_data, filename="nodes.json")},
        format="multipart",
    )

    assert response.status_code == 403, response.content
    assert "venvs" in json.dumps(response.json())
    assert sandbox.create_requests == []
    assert not SandboxVenvBinding.objects.filter(org_id=beta.id).exists()
