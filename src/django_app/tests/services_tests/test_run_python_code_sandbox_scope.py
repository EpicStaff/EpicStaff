"""Every test run Django submits carries its organization as the sandbox `scope`.

The sandbox caps how many executions one organization has in flight, keyed by that
value, so a submission without it would escape the cap and one with another value
would spend another organization's share. It is the organization the run is made in,
whether or not the code uses storage, never an `org_id` from the code's own globals.
Only the sandbox itself (`sandbox_intake`) and the storage server's account creation
(`org_storage`) are replaced.
"""

import pytest

from rbac.models import Organization
from tables.models import Graph, PythonCode, PythonNode
from tables.services.run_python_code_service import RunPythonCodeService


@pytest.mark.django_db
def test_a_test_run_without_storage_is_submitted_under_its_organization(
    default_org, regular_user, sandbox_intake
):
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={"org_id": 999}
    )

    RunPythonCodeService().run_code(
        python_code_id=python_code.pk,
        varaibles={},
        organization_id=default_org.id,
        user=regular_user,
        additional_global_kwargs={"org_id": 998},
    )

    (body,) = sandbox_intake.bodies
    assert body["use_storage"] is False
    assert body["scope"] == str(default_org.id)


@pytest.mark.django_db
def test_a_test_run_of_a_node_is_submitted_under_its_organization(
    org_storage, regular_user, sandbox_intake
):
    org = org_storage(Organization.objects.create(name="Org sandbox scope"))
    graph = Graph.objects.create(name="sandbox-scope", org=org)
    python_code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={"org_id": 999}
    )
    node = PythonNode.objects.create(graph=graph, python_code=python_code)

    RunPythonCodeService().run_target(
        target_type="python_node",
        target_id=node.pk,
        variables={},
        organization_id=org.id,
        user=regular_user,
    )

    (body,) = sandbox_intake.bodies
    assert body["scope"] == str(org.id)
