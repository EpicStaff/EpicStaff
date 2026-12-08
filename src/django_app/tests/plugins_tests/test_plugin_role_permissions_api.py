"""The plugin rows of the Roles matrix: rows for an organization, a role's actions, and writes."""

import pytest
from plugins.models import GrantState, Plugin, PluginRolePermission, PluginState
from rbac.models.enums import BuiltInRole, Permission, ResourceType
from rest_framework.test import APIClient

from tests.plugins_tests.conftest import ROLE_MANAGER_PERMISSIONS
from tests.error_envelope import attr_details

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

ROWS_URL = "/api/admin/plugin-role-permissions/rows/"

EDITABLE_PERMISSIONS = [
    {"action": "read", "description": "Open it.", "defaults": {"org_admin": True, "member": True, "viewer": True}},
    {"action": "update", "description": "Edit places.", "defaults": {"org_admin": True, "member": True, "viewer": False}},
    {"action": "delete", "description": "Change settings.", "defaults": {"org_admin": True, "member": False, "viewer": False}},
]
ALL_ACTIONS = ["read", "update", "delete"]


def _role_url(role):
    return f"/api/admin/plugin-role-permissions/{role.pk}/"


def _store_actions(grant, role, *actions):
    bits = 0
    for action in actions:
        bits |= int(Permission[action.upper()])
    return PluginRolePermission.objects.create(grant=grant, role=role, permissions=bits)


def _put(client, role, *entries):
    body = {"plugins": [{"plugin_identifier": identifier, "actions": list(actions)} for identifier, actions in entries]}
    return client.put(_role_url(role), body, format="json")


def _granted(response):
    return {row["plugin_identifier"]: row["granted"] for row in response.json()["rows"]}


def _error_locs(response):
    return [error["attr"] for error in attr_details(response.json())]


@pytest.fixture
def weather(running_plugin):
    return running_plugin(user_permissions=EDITABLE_PERMISSIONS)


@pytest.fixture
def weather_grant(weather, grant_to, acme):
    return grant_to(weather, acme)


@pytest.fixture
def forecasters(make_custom_role, acme):
    return make_custom_role(acme, "Forecasters")


@pytest.fixture
def role_manager(make_custom_role, make_member, acme):
    """A member of Acme who manages roles but holds only View on Weather."""
    role = make_custom_role(acme, "Role managers", ROLE_MANAGER_PERMISSIONS)
    return make_member(acme, role, "role-manager@example.com"), role


@pytest.fixture
def admin_beta(make_member, role_org_admin, beta):
    return make_member(beta, role_org_admin, "admin-beta-plugins@example.com")


# ---- rows for an organization ----


def test_rows_list_running_plugins_with_an_active_grant_in_the_organization(client_as, admin_acme, acme, beta, weather_grant, running_plugin, grant_to):
    running_plugin(id="ungranted")
    grant_to(running_plugin(id="elsewhere"), beta)
    grant_to(running_plugin(id="suspended"), acme, state=GrantState.SUSPENDED)
    stopped = running_plugin(id="stopped")
    grant_to(stopped, acme)
    Plugin.objects.filter(pk=stopped.pk).update(state=PluginState.FAILED)

    response = client_as(admin_acme).get(ROWS_URL, {"org_id": acme.id})

    assert response.status_code == 200
    assert response.json() == {
        "organization": {"id": acme.id, "name": acme.name},
        "rows": [
            {
                "plugin_identifier": "weather",
                "name": "Weather",
                "icon_url": "/api/plugin-public/weather/icon/?v=0.1.0",
                "actions": [
                    {"action": "read", "label": "View", "description": "Open it."},
                    {"action": "update", "label": "Edit", "description": "Edit places."},
                    {"action": "delete", "label": "Delete", "description": "Change settings."},
                ],
                "ceiling": ALL_ACTIONS,
            }
        ],
    }


def test_the_ceiling_is_the_caller_s_own_actions_in_the_organization(client_as, acme, weather_grant, role_manager):
    manager, manager_role = role_manager
    _store_actions(weather_grant, manager_role, "read")

    response = client_as(manager).get(ROWS_URL, {"org_id": acme.id})

    assert response.json()["rows"][0]["ceiling"] == ["read"]


def test_rows_of_another_organization_are_not_found(client_as, admin_acme, beta, running_plugin, grant_to):
    grant_to(running_plugin(), beta)

    response = client_as(admin_acme).get(ROWS_URL, {"org_id": beta.id})

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "organization_not_found"


def test_a_member_who_cannot_read_roles_is_refused(client_as, member_only, acme, weather_grant):
    response = client_as(member_only).get(ROWS_URL, {"org_id": acme.id})

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"


# ---- a custom role ----


def test_a_custom_role_shows_its_stored_actions(client_as, admin_acme, acme, weather_grant, forecasters):
    _store_actions(weather_grant, forecasters, "read", "update")

    response = client_as(admin_acme).get(_role_url(forecasters), {"org_id": 999999})

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == {"id": forecasters.pk, "name": "Forecasters", "is_built_in": False, "org_id": acme.id}
    assert body["organization"] == {"id": acme.id, "name": acme.name}
    assert body["editable"] is True
    assert [(row["plugin_identifier"], row["granted"], row["ceiling"]) for row in body["rows"]] == [
        ("weather", ["read", "update"], ALL_ACTIONS)
    ]


def test_writing_a_custom_role_round_trips(client_as, admin_acme, weather_grant, forecasters):
    client = client_as(admin_acme)

    written = _put(client, forecasters, ("weather", ["read", "update"]))

    assert written.status_code == 200
    assert _granted(written) == {"weather": ["read", "update"]}
    assert _granted(client.get(_role_url(forecasters))) == {"weather": ["read", "update"]}
    stored = PluginRolePermission.objects.get(grant=weather_grant, role=forecasters)
    assert stored.permissions == int(Permission.READ | Permission.UPDATE)
    assert stored.updated_by == admin_acme


def test_a_write_replaces_every_usable_plugin_of_the_organization(client_as, admin_acme, acme, weather_grant, forecasters, running_plugin, grant_to):
    radar_grant = grant_to(running_plugin(id="radar", name="Radar"), acme)
    _store_actions(weather_grant, forecasters, "read", "update")
    _store_actions(radar_grant, forecasters, "read")

    response = _put(client_as(admin_acme), forecasters, ("radar", ["read"]))

    assert _granted(response) == {"radar": ["read"], "weather": []}
    assert list(PluginRolePermission.objects.values_list("grant_id", flat=True)) == [radar_grant.pk]


def test_a_write_leaves_the_actions_of_a_suspended_grant_alone(client_as, admin_acme, acme, weather_grant, forecasters, running_plugin, grant_to):
    suspended = grant_to(running_plugin(id="radar"), acme, state=GrantState.SUSPENDED)
    _store_actions(suspended, forecasters, "read")

    _put(client_as(admin_acme), forecasters, ("weather", ["read"]))

    assert PluginRolePermission.objects.filter(grant=suspended).exists()


class _RecordingSender:
    def __init__(self):
        self.events = []

    def send(self, events):
        self.events.extend(events)


@pytest.mark.parametrize("actions, recorded", [(["read", "update"], True), ([], False)])
def test_a_write_that_changes_a_role_records_it_updated(
    actions, recorded, client_as, admin_acme, acme, weather_grant, forecasters, monkeypatch, settings,
    django_capture_on_commit_callbacks,
):
    from user_audit import recorder

    settings.USER_AUDIT_TRAIL_ENABLED = True
    sender = _RecordingSender()
    monkeypatch.setattr(recorder, "get_user_audit_sender", lambda: sender)

    with django_capture_on_commit_callbacks(execute=True):
        response = _put(client_as(admin_acme), forecasters, ("weather", actions))

    assert response.status_code == 200, response.content
    expected = [("updated", acme.id, "role", str(forecasters.pk), "Forecasters")] if recorded else []
    assert [
        (event.action, event.org_id, event.target_type, event.target_id, event.target_name)
        for event in sender.events
    ] == expected


def test_an_action_outside_the_caller_s_ceiling_is_refused(client_as, weather_grant, forecasters, role_manager):
    manager, manager_role = role_manager
    _store_actions(weather_grant, manager_role, "read")

    response = _put(client_as(manager), forecasters, ("weather", ["read", "update"]))

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_escalation_denied"
    assert not PluginRolePermission.objects.filter(role=forecasters).exists()


def test_an_unchanged_action_above_the_ceiling_does_not_block_a_change_elsewhere(client_as, acme, weather_grant, forecasters, role_manager, running_plugin, grant_to):
    radar_grant = grant_to(running_plugin(id="radar", name="Radar"), acme)
    manager, manager_role = role_manager
    _store_actions(weather_grant, manager_role, "read")
    _store_actions(radar_grant, manager_role, "read")
    _store_actions(weather_grant, forecasters, "read", "update", "delete")

    response = _put(client_as(manager), forecasters, ("weather", ["read", "update", "delete"]), ("radar", ["read"]))

    assert response.status_code == 200
    assert _granted(response) == {"radar": ["read"], "weather": ["read", "update", "delete"]}


@pytest.mark.parametrize(
    "entries",
    [[("weather", ["read"])], []],
    ids=["removed from the list of actions", "plugin left out of the write"],
)
def test_removing_an_action_above_the_ceiling_is_refused(client_as, weather_grant, forecasters, role_manager, entries):
    manager, manager_role = role_manager
    _store_actions(weather_grant, manager_role, "read")
    _store_actions(weather_grant, forecasters, "read", "update")

    response = _put(client_as(manager), forecasters, *entries)

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_escalation_denied"
    assert _granted(client_as(manager).get(_role_url(forecasters))) == {"weather": ["read", "update"]}


def test_removing_an_action_within_the_ceiling_is_allowed(client_as, weather_grant, forecasters, role_manager):
    manager, manager_role = role_manager
    _store_actions(weather_grant, manager_role, "read", "update")
    _store_actions(weather_grant, forecasters, "read", "update")

    response = _put(client_as(manager), forecasters, ("weather", ["read"]))

    assert response.status_code == 200
    assert _granted(response) == {"weather": ["read"]}


def test_a_superadmin_may_grant_every_action(client_as, superadmin, weather_grant, forecasters):
    response = _put(client_as(superadmin), forecasters, ("weather", ALL_ACTIONS))

    assert response.status_code == 200
    assert _granted(response) == {"weather": ALL_ACTIONS}


def test_a_caller_who_may_read_but_not_update_roles_sees_a_read_only_role(client_as, make_custom_role, make_member, acme, weather_grant, forecasters):
    reader = make_member(acme, make_custom_role(acme, "Role readers", {ResourceType.ROLES.value: ["read"]}), "role-reader-2@example.com")
    client = client_as(reader)

    shown = client.get(_role_url(forecasters)).json()
    written = _put(client, forecasters, ("weather", ["read"]))

    assert (shown["editable"], shown["rows"][0]["ceiling"]) == (False, [])
    assert written.status_code == 403
    assert written.json()["errors"][0]["code"] == "permission_denied"


def test_a_write_without_read_grant_may_still_write(client_as, make_custom_role, make_member, acme, weather_grant, forecasters):
    writer_role = make_custom_role(acme, "Role writers", {ResourceType.ROLES.value: ["update"]})
    _store_actions(weather_grant, writer_role, "read")
    writer = make_member(acme, writer_role, "role-writer@example.com")
    client = client_as(writer)

    written = _put(client, forecasters, ("weather", ["read"]))
    read = client.get(_role_url(forecasters))

    assert written.status_code == 200
    assert _granted(written) == {"weather": ["read"]}
    assert read.status_code == 403


# ---- invalid writes ----


@pytest.mark.parametrize(
    ("entries", "loc"),
    [
        ([("unknown", ["read"])], "plugins[0].plugin_identifier"),
        ([("weather", ["read"]), ("weather", ["read"])], "plugins[1].plugin_identifier"),
        ([("weather", ["read", "export"])], "plugins[0].actions"),
        ([("weather", ["update"])], "plugins[0].actions"),
    ],
    ids=["unknown plugin", "listed twice", "undeclared action", "no read"],
)
def test_an_invalid_write_names_the_problem(client_as, admin_acme, weather_grant, forecasters, entries, loc):
    response = _put(client_as(admin_acme), forecasters, *entries)

    assert response.status_code == 400
    assert response.json()["errors"][0]["code"] == "invalid_plugin_role_permissions"
    assert loc in _error_locs(response)
    assert not PluginRolePermission.objects.exists()


def test_a_plugin_granted_only_to_another_organization_is_invalid(client_as, admin_acme, beta, forecasters, running_plugin, grant_to):
    grant_to(running_plugin(id="radar"), beta)

    response = _put(client_as(admin_acme), forecasters, ("radar", ["read"]))

    assert response.status_code == 400
    assert _error_locs(response) == ["plugins[0].plugin_identifier"]


def test_a_plugin_that_is_not_running_is_invalid(client_as, admin_acme, weather, weather_grant, forecasters):
    Plugin.objects.filter(pk=weather.pk).update(state=PluginState.FAILED)

    response = _put(client_as(admin_acme), forecasters, ("weather", ["read"]))

    assert _error_locs(response) == ["plugins[0].plugin_identifier"]


# ---- built-in roles ----


def test_a_built_in_role_for_an_organization_shows_the_manifest_defaults_read_only(client_as, admin_acme, acme, role_member, weather_grant):
    response = client_as(admin_acme).get(_role_url(role_member), {"org_id": acme.id})

    assert response.status_code == 200
    body = response.json()
    assert body["role"] == {"id": role_member.pk, "name": BuiltInRole.MEMBER, "is_built_in": True, "org_id": None}
    assert body["organization"] == {"id": acme.id, "name": acme.name}
    assert body["editable"] is False
    assert [(row["plugin_identifier"], row["granted"], row["ceiling"]) for row in body["rows"]] == [
        ("weather", ["read", "update"], [])
    ]


def test_a_built_in_role_without_an_organization_leaves_out_organizations_the_caller_cannot_read(client_as, admin_acme, role_viewer, acme, beta, running_plugin, grant_to):
    grant_to(running_plugin(id="acme-only"), acme)
    grant_to(running_plugin(id="beta-only"), beta)

    response = client_as(admin_acme).get(_role_url(role_viewer))

    assert [row["plugin_identifier"] for row in response.json()["rows"]] == ["acme-only"]


def test_a_built_in_role_for_another_organization_is_not_found(client_as, admin_acme, role_member, beta):
    response = client_as(admin_acme).get(_role_url(role_member), {"org_id": beta.id})

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "organization_not_found"


def test_a_built_in_role_cannot_be_written(client_as, superadmin, role_member, weather_grant):
    response = _put(client_as(superadmin), role_member, ("weather", ["read"]))

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "built_in_role_immutable"


# ---- other organizations ----


def test_a_custom_role_of_another_organization_is_not_found(client_as, admin_beta, forecasters):
    response = client_as(admin_beta).get(_role_url(forecasters))

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "role_not_found"


def test_writing_a_custom_role_of_another_organization_is_not_found(client_as, admin_beta, weather_grant, forecasters):
    response = _put(client_as(admin_beta), forecasters, ("weather", ["read"]))

    assert response.status_code == 404
    assert response.json()["errors"][0]["code"] == "role_not_found"
    assert not PluginRolePermission.objects.exists()


# ---- credentials ----


def test_a_user_api_key_may_read(issue_api_key, admin_acme, acme, weather_grant, forecasters):
    raw_key, _ = issue_api_key(user=admin_acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    assert client.get(ROWS_URL, {"org_id": acme.id}).status_code == 200
    assert client.get(_role_url(forecasters)).status_code == 200


def test_an_api_key_cannot_write(issue_api_key, admin_acme, weather_grant, forecasters):
    raw_key, _ = issue_api_key(user=admin_acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    response = _put(client, forecasters, ("weather", ["read"]))

    assert response.status_code == 403
    assert response.json()["errors"][0]["code"] == "permission_denied"
    assert not PluginRolePermission.objects.exists()


def test_the_system_key_cannot_read(issue_api_key, acme, weather_grant):
    raw_key, _ = issue_api_key()
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key)

    assert client.get(ROWS_URL, {"org_id": acme.id}).status_code == 403
