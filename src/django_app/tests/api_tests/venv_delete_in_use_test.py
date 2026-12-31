"""Deleting a virtual environment through the gateway moves it to the recycle bin.

A venv is addressed by its binding, never by the id the sandbox knows it under, so
every test here uses a binding whose upstream id is deliberately a different number:
swapping the two would pass otherwise.

Only live tools and nodes keep a venv: the endpoint refuses while one runs in it, and
before anything is changed upstream. Binned owners and code no tool or node owns never
block. The sandbox service is the external boundary and the only thing replaced here.
"""

import re
from unittest.mock import patch

import pytest
from foundation.transport.http.errors import ClientConnectionError
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import Organization, OrganizationUser
from rbac.models.enums import Permission
from rest_framework import status

from tables.models import PythonCode
from tables.models.graph_models import Graph, PythonNode
from tests.entity_permission_fixtures import client_of, give_rule, make_role
from tests.error_envelope import error_codes, error_text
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
    # Code left behind by a delete from before the owners' cleanup existed.
    _python_code(venv)


def _held_by_binned_node(org, venv):
    # The flow is binned through its own delete, which is how a user gets here.
    graph = Graph.objects.create(name="Flow", org=org)
    PythonNode.objects.create(graph=graph, python_code=_python_code(venv), node_name="Python-Node #1")
    graph.delete()


def _held_by_binned_tool(org, venv):
    tool = PythonCodeTool.objects.create(
        python_code=_python_code(venv), org_id=org.id, name="Old tool", description=""
    )
    tool.delete()


@pytest.mark.django_db
def test_an_unused_venv_moves_to_the_recycle_bin(auth_client, binding, sandbox_client):
    response = delete_venv(auth_client, binding)

    assert response.status_code == status.HTTP_204_NO_CONTENT
    assert not SandboxVenvBinding.objects.filter(pk=binding.pk).exists()
    assert SandboxVenvBinding.deleted_objects.filter(pk=binding.pk).exists()
    # Kept upstream for a restore, in a scope no organization uses; addressed by the
    # id the sandbox knows, not the one this API hands out.
    sandbox_client.remove.assert_not_called()
    sandbox_client.update.assert_called_once_with(
        UPSTREAM_ID, {"scope": f"recycle-bin:{binding.pk}"}
    )
    # A deleted venv is not built.
    sandbox_client.stop_build.assert_called_once_with(UPSTREAM_ID)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("hold", "named_owner"),
    [(_held_by_tool, "Extract PDF"), (_held_by_node, "Transform")],
    ids=["tool", "node"],
)
def test_a_venv_a_live_owner_runs_in_is_refused_before_anything_changes(
    auth_client, default_org, binding, sandbox_client, hold, named_owner
):
    hold(default_org, binding)

    response = delete_venv(auth_client, binding)

    assert response.status_code == status.HTTP_409_CONFLICT
    assert error_codes(response.data) == ["venv_in_use"]
    assert named_owner in error_text(response.data)
    sandbox_client.update.assert_not_called()
    sandbox_client.stop_build.assert_not_called()
    assert SandboxVenvBinding.objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("one_in_view", [True, False], ids=["one-in-view", "all-hidden"])
def test_the_refusal_names_only_owners_in_view_and_never_counts_the_others(
    django_user_model, default_org, binding, sandbox_client, one_in_view
):
    everything = int(Permission.READ | Permission.UPDATE | Permission.DELETE)
    role = make_role(default_org, "Cleaner", venvs=everything, tools=everything, flows=everything)
    user = django_user_model.objects.create_user(
        email="cleaner@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=default_org, role=role)
    _held_by_tool(default_org, binding)
    _held_by_node(default_org, binding)
    give_rule(role, Graph.objects.get(name="Flow"), 0)
    if not one_in_view:
        give_rule(role, PythonCodeTool.objects.get(name="Extract PDF"), 0)

    response = delete_venv(client_of(user, default_org), binding)

    assert response.status_code == status.HTTP_409_CONFLICT, response.content
    told = response.data["errors"][0]["detail"]
    assert ("Extract PDF" in told) is one_in_view
    assert "Transform" not in told
    assert "you don't have access to" in told
    assert not re.search(r"\d", told)
    assert SandboxVenvBinding.objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "hold",
    [_held_by_binned_node, _held_by_binned_tool, _held_by_orphaned_code],
    ids=["binned-node", "binned-tool", "orphaned-code"],
)
def test_binned_owners_and_ownerless_code_do_not_block(
    auth_client, default_org, binding, sandbox_client, hold
):
    hold(default_org, binding)

    assert delete_venv(auth_client, binding).status_code == status.HTTP_204_NO_CONTENT
    assert SandboxVenvBinding.deleted_objects.filter(pk=binding.pk).exists()


@pytest.mark.django_db
def test_a_sandbox_failure_keeps_the_venv_live(auth_client, binding, sandbox_client):
    sandbox_client.update.side_effect = ClientConnectionError("sandbox down")

    response = delete_venv(auth_client, binding)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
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
    sandbox_client.update.assert_not_called()
    assert SandboxVenvBinding.objects.filter(pk=foreign.pk).exists()
