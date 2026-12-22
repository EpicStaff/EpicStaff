"""Deleting a virtual environment through the gateway.

A venv is addressed by its binding, never by the id the sandbox knows it under, so
every test here uses a binding whose upstream id is deliberately a different number:
swapping the two would pass otherwise.

`PythonCode.venv` is PROTECTed, so the database would refuse the delete anyway. The
endpoint refuses first, naming what holds the environment, and before anything is
released upstream. The sandbox service is the external boundary and the only thing
replaced here.
"""

from unittest.mock import patch

import pytest
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import Organization
from rest_framework import status

from tables.models import PythonCode
from tables.models.graph_models import Graph, PythonNode
from tests.error_envelope import error_text
from tools.models import PythonCodeTool

UPSTREAM_ID = "4711"
CLIENT_PATH = "proxies.sandbox.services.VenvService.client_class"


@pytest.fixture
def binding(default_org):
    return SandboxVenvBinding.objects.create(org_id=default_org.id, resource_id=UPSTREAM_ID)


@pytest.fixture
def other_binding(default_org):
    return SandboxVenvBinding.objects.create(org_id=default_org.id, resource_id="4712")


@pytest.fixture
def other_org(db):
    return Organization.objects.create(name="Org VenvDelete Other")


@pytest.fixture
def sandbox_client():
    """The upstream sandbox, replaced so no delete leaves this process."""
    with patch(CLIENT_PATH) as client_class:
        yield client_class.return_value.__enter__.return_value


def delete_venv(auth_client, binding):
    return auth_client.delete(f"/api/venvs/{binding.pk}/")


def _python_code(venv):
    return PythonCode.objects.create(code="def main(): return 1", entrypoint="main", venv=venv)


def _held_by_tool(org, venv):
    PythonCodeTool.objects.create(
        python_code=_python_code(venv), org_id=org.id, name="Extract PDF", description=""
    )


def _held_by_node(org, venv):
    graph = Graph.objects.create(name="Flow", org=org)
    PythonNode.objects.create(graph=graph, python_code=_python_code(venv), node_name="Transform")


def _held_by_orphaned_code(org, venv):
    # Deleting a tool leaves its PythonCode behind, so a row can outlive every owner.
    _python_code(venv)


def _held_by_binned_node(org, venv):
    # A binned node can be restored, so it keeps its environment. The flow is binned
    # through its own delete, which is how a user gets here.
    graph = Graph.objects.create(name="Flow", org=org)
    PythonNode.objects.create(graph=graph, python_code=_python_code(venv), node_name="Python-Node #1")
    graph.delete()


@pytest.mark.django_db
def test_an_unused_venv_is_deleted(auth_client, binding, sandbox_client):
    response = delete_venv(auth_client, binding)

    assert response.status_code == status.HTTP_204_NO_CONTENT
    # The sandbox is told the id it knows, not the one this API hands out.
    sandbox_client.remove.assert_called_once_with(UPSTREAM_ID)
    assert not SandboxVenvBinding.objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("hold", "named_owner"),
    [
        (_held_by_tool, "Extract PDF"),
        (_held_by_node, "Transform"),
        (_held_by_orphaned_code, None),
        (_held_by_binned_node, "Python-Node #1"),
    ],
    ids=["tool", "node", "orphaned-code", "binned-node"],
)
def test_a_venv_still_in_use_is_refused_before_anything_is_released(
    auth_client, default_org, binding, sandbox_client, hold, named_owner
):
    hold(default_org, binding)

    response = delete_venv(auth_client, binding)

    assert response.status_code == status.HTTP_409_CONFLICT
    if named_owner:
        assert named_owner in error_text(response.data)
    # Refusing after the upstream delete would leave the binding pointing at a
    # venv that no longer exists.
    sandbox_client.remove.assert_not_called()
    assert SandboxVenvBinding.objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_code_in_another_venv_does_not_block_this_one(
    auth_client, default_org, binding, other_binding, sandbox_client
):
    _held_by_tool(default_org, other_binding)

    assert delete_venv(auth_client, binding).status_code == status.HTTP_204_NO_CONTENT


@pytest.mark.django_db
def test_a_venv_of_another_org_is_not_found(auth_client, other_org, sandbox_client):
    """Cross-org is a 404, never a 403: the binding's existence is not disclosed."""
    foreign = SandboxVenvBinding.objects.create(org_id=other_org.id, resource_id="4713")

    assert delete_venv(auth_client, foreign).status_code == status.HTTP_404_NOT_FOUND
    sandbox_client.remove.assert_not_called()
    assert SandboxVenvBinding.objects.filter(pk=foreign.pk).exists()
