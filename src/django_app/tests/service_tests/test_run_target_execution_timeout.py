"""A panel test run of a node's code is killed at the same limit as a real run.

Invariant: `RunPythonCodeService.run_target` submits the code's timeout, in seconds, as the
sandbox request's `timeout`, so the sandbox applies it (capped at its maximum) instead of its
default. A test run of a python code tool's code submits the code's own timeout too, as a real
tool run does. Only the sandbox (`sandbox_intake`) and the storage server's account creation
(`org_storage`) are replaced.
"""

import pytest

from rbac.models import Organization
from tables.models import Graph, PythonCode
from tables.models.graph_models import PythonNode, WebhookTriggerNode
from tables.services.run_python_code_service import RunPythonCodeService
from tools.models import PythonCodeTool


@pytest.fixture
def org(db, org_storage):
    # A node's code always uses storage, so a test run of it mints a storage account.
    return org_storage(Organization.objects.create(name="Org run target execution timeout"))


@pytest.fixture
def graph(org):
    return Graph.objects.create(name="run-target-execution-timeout", org=org)


@pytest.fixture
def user(django_user_model):
    return django_user_model.objects.create_user(
        email="run-target-execution-timeout@example.com", password="StrongPass123!"
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target_type", "model"),
    [("python_node", PythonNode), ("webhook_trigger_node", WebhookTriggerNode)],
)
def test_test_run_publishes_the_code_timeout(
    org, graph, user, sandbox_intake, target_type, model
):
    python_code = PythonCode.objects.create(code="def main(): return 1", execution_timeout=42)
    node = model.objects.create(graph=graph, node_name="timed", python_code=python_code)

    RunPythonCodeService().run_target(
        target_type=target_type,
        target_id=node.pk,
        variables={},
        organization_id=org.id,
        user=user,
    )

    [task] = sandbox_intake.bodies
    assert task["timeout"] == 42


@pytest.mark.django_db
def test_tool_code_test_run_publishes_the_code_timeout(org, user, sandbox_intake):
    python_code = PythonCode.objects.create(code="def main(): return 1", execution_timeout=42)
    PythonCodeTool.objects.create(
        name="timeout-tool", description="tool", org=org, python_code=python_code
    )

    RunPythonCodeService().run_code(
        python_code_id=python_code.pk,
        varaibles={},
        organization_id=org.id,
        user=user,
    )

    [task] = sandbox_intake.bodies
    assert task["timeout"] == 42
