"""A plugin's status in one organization and the caller's actions there: the status table, what
each fact adds, that only the caller's own request shows, and that every action offered is one
the endpoint accepts and every one left out is refused."""

import json
from pathlib import Path

import pytest
import rbac
from plugins.access.declared_access import NON_DECLARABLE_RESOURCE_TYPES
from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import RESOURCE_TYPE_METADATA, grantable_bits_for
from django.db import transaction
from django.utils import timezone
from plugins.access.organization_plugin_state import (
    AddBlocked,
    AddBlockedCode,
    OrganizationPluginStateReader,
    OrganizationStatus,
    PendingReason,
    RequestBlockedCode,
    exceeded_resource_types,
    organization_status,
)
from plugins.models import (
    GrantState,
    Plugin,
    PluginGrant,
    PluginRequest,
    PluginRevocationNotice,
    PluginState,
    PluginUpgrade,
    SuspensionCause,
    UpgradeStage,
)
from plugins.market.market_updates import market_update_of
from plugins.serializers.organization_plugins import OrganizationPluginSerializer
from rbac.access.effective import EffectivePermissions
from rbac.access.resolver import PermissionResolver
from rbac.models.enums import Permission, ResourceType

from tests.plugins_tests.conftest import WEATHER_ACCESS, upload_file
from tests.plugins_tests.market_helpers import smtp_relay  # noqa: F401
from tests.plugins_tests.package_builder import build_package, sample_manifest

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

# Every bit Weather 0.4.0 declares but secrets: only a custom role is ever below a plugin's access.
LIMITED_ADMIN_PERMISSIONS = {
    ResourceType.ORGANIZATIONS: Permission.READ | Permission.UPDATE,
    ResourceType.FLOWS: Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.USE,
    ResourceType.FILES: Permission.READ | Permission.CREATE,
    ResourceType.LLM_CONFIGS: Permission.READ | Permission.CREATE,
}


# ---- the status table ----


@pytest.mark.parametrize(
    ("plugin_state", "grant_state", "revoked", "update_pending", "expected"),
    [
        pytest.param(None, None, False, False, "unavailable", id="no approved version"),
        pytest.param("running", None, False, False, "available", id="running, no grant"),
        pytest.param("running", None, True, True, "available", id="a revoked or updatable plugin is still available"),
        pytest.param("maintenance", None, False, False, "unavailable", id="in maintenance, no grant"),
        pytest.param("uninstalling", None, False, False, "unavailable", id="uninstalled, no grant"),
        pytest.param("failed", None, False, False, "unavailable", id="failed, no grant"),
        pytest.param("running", "suspended", True, True, "suspended", id="suspended wins over everything"),
        pytest.param("uninstalling", "suspended", False, False, "suspended", id="suspended by the uninstall"),
        pytest.param("purging", "purging", False, False, "suspended", id="data being deleted"),
        pytest.param("running", "active", True, True, "revoked", id="revoked wins over an update"),
        pytest.param("running", "active", False, True, "update_pending", id="update pending"),
        pytest.param("running", "active", False, False, "added", id="added"),
        pytest.param("running", "granting", False, False, "added", id="being installed"),
        pytest.param("running", "install_failed", False, False, "added", id="install failed"),
        pytest.param("maintenance", "active", False, False, "added", id="added, the plugin in maintenance"),
    ],
)
def test_the_status_is_the_first_row_that_matches(plugin_state, grant_state, revoked, update_pending, expected):
    status = organization_status(
        plugin_state=plugin_state, grant_state=grant_state, revoked=revoked, update_pending=update_pending
    )

    assert status == expected


@pytest.mark.parametrize(
    ("held", "declared", "expected"),
    [
        pytest.param({"secrets": 3}, {"secrets": 3}, (), id="holds all of it"),
        pytest.param({"secrets": 3}, {"secrets": 2}, (), id="holds more"),
        pytest.param({"flows": 3}, {"flows": 2 | 4, "files": 2}, ("files", "flows"), id="lacks some, by name"),
        pytest.param({"llm_configs": 3}, {"llm_configs": 16}, (), id="a bit not grantable on the resource is ignored"),
        pytest.param({}, {}, (), id="declares nothing"),
    ],
)
def test_exceeded_resource_types_name_where_the_role_lacks_declared_access(held, declared, expected):
    effective = EffectivePermissions(is_superadmin=False, role=None, by_resource=held)

    assert exceeded_resource_types(effective, declared) == expected


def test_the_built_in_org_admin_holds_every_action_a_plugin_can_declare():
    roles = json.loads((Path(rbac.__file__).parent / "access" / "builtin_roles.json").read_text())
    org_admin = roles["Org Admin"]["permissions"]
    lacking = {
        entry["code"]: missing
        for entry in RESOURCE_TYPE_METADATA
        if entry["code"] not in NON_DECLARABLE_RESOURCE_TYPES
        and (
            missing := [
                action
                for action in bitmask_to_actions(grantable_bits_for(entry["code"]), entry["applicable_actions"])
                if action not in org_admin.get(entry["code"], [])
            ]
        )
    }

    # So the ceiling only ever stops a custom role; if this changes, built-in Org Admins start
    # seeing add_blocked for plugins declaring what they lack.
    assert lacking == {}


def test_a_superadmin_lacks_nothing():
    superadmin = EffectivePermissions(is_superadmin=True, role=None, by_resource={})

    assert exceeded_resource_types(superadmin, {"secrets": int(Permission.UPDATE)}) == ()


# ---- what each fact adds ----


class FakeNotifier:
    def __init__(self, available=True):
        self.available = available

    def is_available(self):
        return self.available


def _state(plugin, organization, user, *, notifier=None):
    loaded = Plugin.objects.with_upgrade_facts(with_manifest=True).get(pk=plugin.pk)
    return OrganizationPluginStateReader(notifier=notifier or FakeNotifier()).for_plugin(
        loaded,
        organization.pk,
        user,
        PermissionResolver().resolve(user, organization.pk),
        market_update=market_update_of(loaded),
    )


@pytest.fixture
def weather(running_plugin):
    return running_plugin()


@pytest.fixture
def limited_admin(acme, custom_role_user):
    return custom_role_user(acme, "limited-admin-xorg@example.com", LIMITED_ADMIN_PERMISSIONS)


def _open_upgrade(plugin, installation, superadmin, version="0.2.0"):
    data = build_package(manifest=sample_manifest(version=version))
    newer = installation.upload(upload_file(data, f"weather-{version}.esplugin"), len(data), superadmin)
    current = plugin.current_package
    return PluginUpgrade.objects.create(
        plugin=plugin,
        from_package=current,
        to_package=newer,
        from_version=current.version,
        to_version=version,
        stage=UpgradeStage.PREPARING,
    )


def _notice(plugin, version="0.1.0", replacement="0.1.1"):
    now = timezone.now()
    return PluginRevocationNotice.objects.create(
        plugin=plugin,
        version=version,
        source_name="Acme market",
        source_url="https://acme-market.example/",
        reason="Leaks places.",
        revoked_at=now,
        replacement_version=replacement,
        found_at=now,
    )


def test_an_open_upgrade_makes_an_added_plugin_update_pending_with_its_version(
    weather, acme, admin_acme, grant_to, installation, superadmin
):
    grant_to(weather, acme)
    _open_upgrade(weather, installation, superadmin)

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.pending_version, state.pending_reason) == (
        OrganizationStatus.UPDATE_PENDING,
        "0.2.0",
        PendingReason.UPGRADING,
    )


def test_a_failed_plugin_wide_upgrade_says_it_failed(weather, acme, admin_acme, grant_to, installation, superadmin):
    grant_to(weather, acme)
    upgrade = _open_upgrade(weather, installation, superadmin)
    PluginUpgrade.objects.filter(pk=upgrade.pk).update(failed_at=timezone.now(), last_error="build failed")

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.pending_version, state.pending_reason) == (
        OrganizationStatus.UPDATE_PENDING,
        "0.2.0",
        PendingReason.UPGRADE_FAILED,
    )


def test_the_organization_s_own_failed_upgrade_wins_over_a_plugin_wide_one_on_its_way(
    weather, acme, admin_acme, grant_to, installation, superadmin
):
    grant_to(weather, acme, state=GrantState.UPGRADE_FAILED)
    _open_upgrade(weather, installation, superadmin)

    state = _state(weather, acme, admin_acme)

    assert (state.pending_version, state.pending_reason) == ("0.1.0", PendingReason.UPGRADE_FAILED)


@pytest.mark.parametrize("grant_state", [GrantState.SUSPENDED, GrantState.PURGING])
def test_nothing_is_pending_for_a_suspended_grant(weather, acme, admin_acme, grant_to, installation, superadmin, grant_state):
    grant_to(weather, acme, state=grant_state)
    _open_upgrade(weather, installation, superadmin)

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.pending_version, state.pending_reason) == (OrganizationStatus.SUSPENDED, None, None)


def test_nothing_pending_has_no_reason(weather, acme, admin_acme, grant_to):
    grant_to(weather, acme)

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.pending_version, state.pending_reason) == (OrganizationStatus.ADDED, None, None)


@pytest.mark.parametrize(
    ("grant_state", "reason"),
    [(GrantState.UPGRADING, PendingReason.UPGRADING), (GrantState.UPGRADE_FAILED, PendingReason.UPGRADE_FAILED)],
)
def test_an_upgrading_grant_is_update_pending_towards_the_version_the_plugin_runs(
    weather, acme, admin_acme, grant_to, grant_state, reason
):
    grant_to(weather, acme, state=grant_state)

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.pending_version, state.pending_reason) == (
        OrganizationStatus.UPDATE_PENDING,
        "0.1.0",
        reason,
    )


def test_a_revoked_version_is_revoked_even_with_an_upgrade_on_its_way(
    weather, acme, admin_acme, grant_to, installation, superadmin
):
    grant_to(weather, acme)
    _open_upgrade(weather, installation, superadmin)
    _notice(weather)

    state = _state(weather, acme, admin_acme)
    data = OrganizationPluginSerializer(state).data

    assert state.status == OrganizationStatus.REVOKED
    assert data["revocation"] == {"reason": "Leaks places.", "replacement_version": "0.1.1"}
    assert data["pending_version"] == "0.2.0"


def test_a_withdrawn_notice_or_one_of_another_version_does_not_revoke(weather, acme, admin_acme, grant_to):
    grant_to(weather, acme)
    _notice(weather, version="0.0.9")
    PluginRevocationNotice.objects.create(
        plugin=weather, version="0.1.0", source_name="M", source_url="https://m.example/", reason="r",
        revoked_at=timezone.now(), found_at=timezone.now(), withdrawn_at=timezone.now(),
    )

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.revocation) == (OrganizationStatus.ADDED, None)


def test_an_admin_sees_add_blocked_for_a_plugin_beyond_their_role_and_a_superadmin_sees_add(
    weather_backend, acme, limited_admin, superadmin
):
    plugin = weather_backend()

    admin = _state(plugin, acme, limited_admin)
    superadmin_state = _state(plugin, acme, superadmin)

    assert (admin.status, admin.actions) == (OrganizationStatus.AVAILABLE, ())
    assert admin.add_blocked == AddBlocked(AddBlockedCode.ACCESS_EXCEEDS_ROLE, ("secrets",))
    assert (superadmin_state.actions, superadmin_state.add_blocked) == (("add",), None)


def test_the_ceiling_blocks_adding_back_too(weather_backend, acme, limited_admin, grant_to):
    plugin = weather_backend()
    grant = grant_to(plugin, acme, state=GrantState.SUSPENDED)
    PluginGrant.objects.filter(pk=grant.pk).update(suspension_cause=SuspensionCause.ORGANIZATION)

    state = _state(plugin, acme, limited_admin)

    assert (state.status, state.actions) == (OrganizationStatus.SUSPENDED, ())
    assert state.add_blocked == AddBlocked(AddBlockedCode.ACCESS_EXCEEDS_ROLE, ("secrets",))


def test_add_blocked_is_left_out_when_nothing_would_be_turned_on(weather_backend, acme, limited_admin, grant_to):
    plugin = weather_backend()
    grant_to(plugin, acme)

    state = _state(plugin, acme, limited_admin)

    assert (state.status, state.actions, state.add_blocked) == (OrganizationStatus.ADDED, ("remove",), None)


def test_only_the_caller_s_own_request_shows(weather, acme, member_only, viewer_only, admin_acme):
    asked_at = timezone.now()
    PluginRequest.objects.create(
        org=acme, created_by=member_only, plugin_identifier="weather", requested_at=asked_at, notified_at=None
    )

    mine = _state(weather, acme, member_only)
    theirs = _state(weather, acme, viewer_only)

    assert mine.request.requested_at == asked_at and mine.request.notified is False
    assert mine.actions == ()
    assert theirs.request is None and theirs.actions == ("request",)


def test_a_request_in_another_organization_never_shows(weather, acme, beta, member_only, admin_acme):
    PluginRequest.objects.create(org=beta, created_by=member_only, plugin_identifier="weather", requested_at=timezone.now())

    state = _state(weather, acme, member_only)

    assert (state.request, state.actions) == (None, ("request",))


def test_without_email_a_member_sees_why_they_cannot_request(weather, acme, member_only, admin_acme):
    state = _state(weather, acme, member_only, notifier=FakeNotifier(available=False))

    assert (state.request_blocked, state.actions) == (RequestBlockedCode.EMAIL_UNAVAILABLE, ())


def test_without_an_admin_with_an_address_a_member_sees_why_they_cannot_request(weather, acme, member_only):
    state = _state(weather, acme, member_only)

    assert (state.request_blocked, state.actions) == (RequestBlockedCode.NO_RECIPIENT, ())


def test_someone_who_can_add_it_is_never_told_about_requests(weather, acme, admin_acme):
    state = _state(weather, acme, admin_acme, notifier=FakeNotifier(available=False))

    assert (state.request, state.request_blocked, state.actions) == (None, None, ("add",))


def test_the_installed_release_says_what_the_approved_version_gives_each_built_in_role(weather_backend, acme, admin_acme):
    plugin = weather_backend()

    release = OrganizationPluginSerializer(_state(plugin, acme, admin_acme)).data["installed_release"]

    assert release["version"] == "0.2.0"
    assert release["user_permissions"] == [
        {
            "action": "read",
            "label": "View",
            "description": "Open Weather and see forecasts.",
            "defaults": {"org_admin": True, "member": True, "viewer": False},
        }
    ]
    assert [entry["resource_type"] for entry in release["access"]] == ["flows", "files", "secrets", "llm_configs"]
    assert release["uses_database"] is False
    assert release["outbound_hosts"] == []
    assert "runs_code_in_sandbox" in [warning["code"] for warning in release["warnings"]]


def test_another_organization_s_grant_never_shows(weather, acme, beta, admin_acme, grant_to):
    grant_to(weather, beta, state=GrantState.SUSPENDED)

    state = _state(weather, acme, admin_acme)

    assert (state.status, state.grant, state.actions) == (OrganizationStatus.AVAILABLE, None, ("add",))


# ---- the actions offered are exactly the ones accepted ----


SCENARIOS = ["available", "added", "removed", "suspended by a superadmin", "uninstalled", "not running"]
ACTION_URLS = {"add": "", "resume": "resume/", "remove": "remove/", "request": "requests/"}


def _arrange(scenario, plugin, organization, grant_to):
    if scenario == "not running":
        Plugin.objects.filter(pk=plugin.pk).update(state=PluginState.MAINTENANCE)
        return
    if scenario == "available":
        return
    if scenario == "added":
        grant_to(plugin, organization)
        return
    cause = {
        "removed": SuspensionCause.ORGANIZATION,
        "suspended by a superadmin": SuspensionCause.GRANT,
        "uninstalled": SuspensionCause.UNINSTALL,
    }[scenario]
    grant = grant_to(plugin, organization, state=GrantState.SUSPENDED)
    PluginGrant.objects.filter(pk=grant.pk).update(suspension_cause=cause, suspended_at=timezone.now())
    if scenario == "uninstalled":
        Plugin.objects.filter(pk=plugin.pk).update(state=PluginState.UNINSTALLING)


@pytest.mark.parametrize("user", ["admin_acme", "member_only", "viewer_only", "superadmin"])
@pytest.mark.parametrize("scenario", SCENARIOS)
def test_every_action_offered_is_accepted_and_every_other_is_refused(
    request, client_as, acme, admin_acme, weather, grant_to, smtp_relay, user, scenario
):
    caller = request.getfixturevalue(user)
    _arrange(scenario, weather, acme, grant_to)
    offered = set(_state(weather, acme, caller).actions)
    client = client_as(caller)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))

    accepted = set()
    for action, path in ACTION_URLS.items():
        with transaction.atomic():
            response = client.post(f"/api/plugins/weather/organization/{path}")
            transaction.set_rollback(True)
        assert response.status_code < 300 or 400 <= response.status_code < 500, response.content
        if response.status_code < 300:
            accepted.add(action)

    assert offered == accepted
