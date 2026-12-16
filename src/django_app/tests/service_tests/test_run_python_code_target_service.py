"""RunPythonCodeService.run_target submits a node's code to the sandbox in the
environment a real run would use. Only the sandbox itself (`sandbox_intake`) and the
storage server's account creation (`org_storage`) are replaced."""

import pytest
from proxies.sandbox.models import SandboxVenvBinding

from rbac.models import Organization
from tables.models import Graph, PythonCode, PythonNode
from tables.services.converter_service import ConverterService
from tables.services.run_python_code_service import RunPythonCodeService


@pytest.fixture
def org(db, org_storage):
    # A node's code always uses storage, so a test run of it mints a storage account.
    return org_storage(Organization.objects.create(name="Org run target service"))


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="run-target-service", org=org)


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="run-target-service@example.com", password="StrongPass123!"
    )


@pytest.mark.django_db
def test_python_node_runs_in_the_same_venv_as_a_real_run(org, graph, user, sandbox_intake):
    """And the sandbox is told the id it knows, not the binding's.

    The binding pk and the upstream id are different numbers here on purpose: the
    sandbox has no idea what a binding is, so sending the wrong one would silently
    run the code in another environment, or in none.
    """
    venv = SandboxVenvBinding.objects.create(org_id=org.id, resource_id="4711")
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", venv=venv
    )
    node = PythonNode.objects.create(graph=graph, python_code=python_code)
    real_run_venv_id = (
        ConverterService()
        .convert_python_node_to_pydantic(node, graph_id=graph.pk, session_id=1)
        .python_code.venv_id
    )

    RunPythonCodeService().run_target(
        target_type="python_node",
        target_id=node.pk,
        variables={},
        organization_id=org.id,
        user=user,
    )

    [task] = sandbox_intake.bodies
    assert task["venv_id"] == real_run_venv_id == 4711
    assert task["venv_id"] != venv.pk
