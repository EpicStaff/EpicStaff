"""Every SuperAdmin plugin view (`plugins.views.admin_*`) is for a signed-in SuperAdmin only.

A new admin view that inherits DRF's default authentication would read plugin credentials, and
one without `IsSuperadmin` and `DenyApiKeyAuth` would serve deployment-wide data to an org admin
or to an API key. This walks the routed views, so a new admin view is checked without being listed.
"""

import pytest
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from rbac.access.gates import DenyApiKeyAuth, IsSuperadmin

from tests.plugins_tests.view_walker import drf_views

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled")]

# Admin views open to more than SuperAdmins, with why. Still checked for plugin credentials.
NOT_SUPERADMIN_ONLY = {
    "plugins.views.admin_role_permissions.PluginRolePermissionViewSet": (
        "the Roles matrix: an Org Admin edits their own organization's roles, a cross-org admin "
        "surface gated by HasResourcePermissionAnywhere and checked per organization by its service"
    ),
}


def _admin_views():
    return [view for view in drf_views() if view.view_class.__module__.startswith("plugins.views.admin_")]


def test_the_market_views_are_among_the_admin_views_checked():
    routes = {view.route for view in _admin_views()}

    assert {
        "api/admin/plugin-market-sources/",
        "api/admin/plugin-market-sources/preview/",
        "api/admin/plugin-market-sources/<int:source_id>/",
        "api/admin/plugin-market-sources/<int:source_id>/sync/",
        "api/admin/plugin-market-sources/<int:source_id>/keys/confirm/",
        "api/admin/plugin-market-sources/<int:source_id>/read-token/",
        "api/admin/plugin-store/install/",
    } <= routes


def test_the_store_list_is_no_admin_route():
    routes = {view.route for view in drf_views()}

    assert "api/admin/plugin-store/" not in routes
    assert "api/plugin-store/" in routes


def test_every_exemption_names_a_routed_admin_view():
    routed = {view.dotted_path for view in _admin_views()}

    assert set(NOT_SUPERADMIN_ONLY) <= routed


def test_every_admin_view_reads_no_plugin_credential_and_admits_only_a_signed_in_superadmin():
    refusals = []
    for view in _admin_views():
        if PluginServiceAccountAuthentication in view.authentication_classes:
            refusals.append(f"{view.dotted_path} ({view.route}) reads plugin service-account keys")
        if view.dotted_path in NOT_SUPERADMIN_ONLY:
            continue
        for action, permission_classes in view.permission_classes_by_action.items():
            missing = {IsSuperadmin, DenyApiKeyAuth} - set(permission_classes)
            if missing:
                names = ", ".join(sorted(gate.__name__ for gate in missing))
                refusals.append(f"{view.dotted_path} ({view.route}, {action}) lacks {names}")

    assert refusals == []
