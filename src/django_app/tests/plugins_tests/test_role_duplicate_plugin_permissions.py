"""Duplicating a role copies its plugin actions, within the duplicating caller's own."""

import pytest
from plugins.models import PluginRolePermission
from plugins.packages.spa_publisher import SpaPublisher
from rbac.models import Role
from rbac.models.enums import Permission

from tests.plugins_tests.conftest import ROLE_MANAGER_PERMISSIONS
from tests.error_envelope import error_codes

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]


@pytest.fixture(autouse=True)
def _no_spa_symlink(monkeypatch):
    """Publishing the SPA is not under test; the symlink it makes needs a privilege Windows lacks."""
    monkeypatch.setattr(SpaPublisher, "switch_current", lambda self, identifier, version: None)

PERMISSIONS = [
    {"action": "read", "description": "Open it.", "defaults": {"org_admin": True, "member": True, "viewer": True}},
    {"action": "update", "description": "Edit places.", "defaults": {"org_admin": True, "member": True, "viewer": False}},
]


def _store(grant, role, *actions):
    bits = 0
    for action in actions:
        bits |= int(Permission[action.upper()])
    PluginRolePermission.objects.create(grant=grant, role=role, permissions=bits)


def _duplicate(client, role, org):
    return client.post(f"/api/admin/roles/{role.id}/duplicate/", {"name": "Copy", "org_id": org.id}, format="json")


def _copied_actions(name):
    copy = Role.objects.get(name=name)
    return {row.grant_id: row.permissions for row in PluginRolePermission.objects.filter(role=copy)}


def test_the_copy_has_the_source_s_plugin_actions(client_as, admin_acme, acme, running_plugin, grant_to, make_custom_role):
    grant = grant_to(running_plugin(user_permissions=PERMISSIONS), acme)
    source = make_custom_role(acme, "Forecasters")
    _store(grant, source, "read", "update")

    response = _duplicate(client_as(admin_acme), source, acme)

    assert response.status_code == 201
    assert _copied_actions("Copy") == {grant.pk: int(Permission.READ) | int(Permission.UPDATE)}


def test_a_copy_beyond_the_caller_s_plugin_actions_is_refused_and_leaves_no_role(
    client_as, make_member, acme, running_plugin, grant_to, make_custom_role
):
    grant = grant_to(running_plugin(user_permissions=PERMISSIONS), acme)
    manager_role = make_custom_role(acme, "Role managers", ROLE_MANAGER_PERMISSIONS)
    _store(grant, manager_role, "read")
    manager = make_member(acme, manager_role, "manager@example.com")
    source = make_custom_role(acme, "Forecasters")
    _store(grant, source, "read", "update")

    response = _duplicate(client_as(manager), source, acme)

    assert response.status_code == 403
    assert error_codes(response.json())[0] == "permission_escalation_denied"
    assert not Role.objects.filter(name="Copy").exists()


def test_plugin_actions_of_another_organization_are_not_copied(
    client_as, superadmin, acme, beta, running_plugin, grant_to, make_custom_role
):
    plugin = running_plugin(user_permissions=PERMISSIONS)
    beta_grant = grant_to(plugin, beta)
    grant_to(plugin, acme)
    source = make_custom_role(beta, "Beta forecasters")
    _store(beta_grant, source, "read", "update")

    response = _duplicate(client_as(superadmin), source, acme)

    assert response.status_code == 201
    assert _copied_actions("Copy") == {}
