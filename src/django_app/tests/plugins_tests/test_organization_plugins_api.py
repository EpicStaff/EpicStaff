"""Someone acting in an organization adds a plugin to it from the Store, removes it, and adds it
back: who may, the escalation ceiling, that a SuperAdmin's suspension binds the organization,
and that no other organization's grant is ever reached."""

import pytest
from ai_models.models import DefaultModels
from django.db import transaction
from django.utils import timezone
from plugins.access.declared_access import package_declared_access_bits
from plugins.configuration.grace_period import grace_period
from plugins.exceptions import GrantSuspendedBySuperadminError
from plugins.identity.plugin_login_tokens import issue_plugin_login_token
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from plugins.lifecycle.suspension_service import PluginSuspensionService
from plugins.models import (
    ActivityAction,
    GrantState,
    Plugin,
    PluginActivityEvent,
    PluginGrant,
    PluginHookJob,
    PluginServiceAccount,
    PluginServiceAccountKey,
    PluginState,
    SuspensionCause,
)
from rbac.access.gates import DenyApiKeyAuth
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.models.enums import Permission, ResourceType
from rest_framework.permissions import IsAuthenticated
from rest_framework.test import APIClient

from tests.plugins_tests.conftest import WEATHER_ACCESS
from tests.plugins_tests.market_helpers import smtp_relay  # noqa: F401
from tests.plugins_tests.suspension_helpers import flow, llm_config, own
from tests.plugins_tests.view_walker import drf_views

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")]

ADD, RESUME, PREVIEW, REMOVE, REQUEST = "", "resume/", "removal-preview/", "remove/", "requests/"
ALL_ACTIONS = [ADD, RESUME, PREVIEW, REMOVE, REQUEST]
# Organizations update and every bit Weather 0.4.0 declares but secrets: the built-in Org Admin
# holds every bit a plugin can declare, so only a custom role is ever below a plugin's access.
LIMITED_ADMIN_PERMISSIONS = {
    ResourceType.ORGANIZATIONS: Permission.READ | Permission.UPDATE,
    ResourceType.FLOWS: Permission.READ | Permission.CREATE | Permission.UPDATE | Permission.USE,
    ResourceType.FILES: Permission.READ | Permission.CREATE,
    ResourceType.LLM_CONFIGS: Permission.READ | Permission.CREATE,
}


def _url(action: str = ADD, identifier: str = "weather") -> str:
    return f"/api/plugins/{identifier}/organization/{action}"


def _call(client, action: str, identifier: str = "weather"):
    if action == PREVIEW:
        return client.get(_url(action, identifier))
    return client.post(_url(action, identifier))


def _in_org(client, organization):
    client.credentials(HTTP_X_ORGANIZATION_ID=str(organization.pk))
    return client


@pytest.fixture
def weather(running_plugin):
    """Weather without a backend, approved and running; within Org Admin's ceiling."""
    return running_plugin()


@pytest.fixture
def limited_admin(acme, custom_role_user):
    return custom_role_user(acme, "limited-admin-xorg@example.com", LIMITED_ADMIN_PERMISSIONS)


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    return _in_org(client_as(admin_acme), acme)


@pytest.fixture
def superadmin_in(client_as, superadmin):
    def _make(organization):
        return _in_org(client_as(superadmin), organization)

    return _make


def _grant(plugin, organization):
    return PluginGrant.objects.get(plugin=plugin, org=organization)


def _suspend(grant, cause, superadmin):
    return PluginSuspensionService().suspend(grant.plugin.identifier, grant.pk, superadmin, cause=cause)


# ---- add ----


def test_an_org_admin_adds_a_plugin_to_their_organization(admin_client, weather, acme, admin_acme, log_messages):
    response = admin_client.post(_url())

    assert response.status_code == 201, response.content
    body = response.json()
    assert (body["plugin_identifier"], body["status"], body["actions"]) == ("weather", "added", ["remove"])
    assert body["grant"] == {"state": "active", "suspension_cause": None, "suspended_at": None, "purge_after": None}
    grant = _grant(weather, acme)
    assert (grant.state, grant.created_by_id) == (GrantState.ACTIVE, admin_acme.pk)
    event = PluginActivityEvent.objects.get(action=ActivityAction.GRANT_CREATED)
    assert (event.actor_kind, event.actor_user_id, event.organization_id) == ("member", admin_acme.pk, acme.pk)
    assert any("PluginGrantService.grant" in message and "via=organization" in message for message in log_messages)


def test_adding_a_plugin_with_a_backend_and_an_install_hook_starts_installing_it(
    client_as, admin_acme, acme, weather_backend
):
    plugin = weather_backend(hooks={"install": True})

    response = _in_org(client_as(admin_acme), acme).post(_url())

    assert response.status_code == 201, response.content
    assert (response.json()["status"], response.json()["grant"]["state"]) == ("added", "granting")
    grant = _grant(plugin, acme)
    assert PluginServiceAccount.objects.filter(grant=grant).exists()
    assert PluginHookJob.objects.filter(grant=grant, kind="install").count() == 1


@pytest.mark.parametrize("user", ["member_only", "viewer_only", "custom_reader"])
def test_a_role_without_organizations_update_cannot_add(request, client_as, acme, weather, custom_role_user, user):
    if user == "custom_reader":
        caller = custom_role_user(acme, "reader-xorg@example.com", {ResourceType.ORGANIZATIONS: Permission.READ})
    else:
        caller = request.getfixturevalue(user)

    response = _in_org(client_as(caller), acme).post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "permission_denied")
    assert not PluginGrant.objects.exists()


def test_a_custom_role_holding_organizations_update_may_add(client_as, acme, weather, custom_role_user):
    caller = custom_role_user(
        acme, "custom-admin-xorg@example.com", {ResourceType.ORGANIZATIONS: Permission.READ | Permission.UPDATE}
    )

    response = _in_org(client_as(caller), acme).post(_url())

    assert response.status_code == 201, response.content
    assert _grant(weather, acme).created_by_id == caller.pk


def test_a_superadmin_adds_in_any_organization_and_is_recorded_as_one(superadmin_in, superadmin, beta, weather):
    response = superadmin_in(beta).post(_url())

    assert response.status_code == 201, response.content
    assert _grant(weather, beta).created_by_id == superadmin.pk
    assert PluginActivityEvent.objects.get(action=ActivityAction.GRANT_CREATED).actor_kind == "superadmin"


def test_a_plugin_declaring_access_the_caller_s_role_lacks_is_refused_and_a_superadmin_may_add_it(
    client_as, limited_admin, acme, superadmin_in, weather_backend
):
    plugin = weather_backend()

    refused = _in_org(client_as(limited_admin), acme).post(_url())
    added = superadmin_in(acme).post(_url())

    assert (refused.status_code, refused.json()["errors"][0]["code"]) == (403, "permission_escalation_denied")
    assert added.status_code == 201, added.content
    assert _grant(plugin, acme).created_by.is_superadmin


def test_a_custom_role_holding_everything_the_plugin_declares_may_add_it(client_as, limited_admin, acme, weather_backend):
    weather_backend(access=WEATHER_ACCESS[:2])

    assert _in_org(client_as(limited_admin), acme).post(_url()).status_code == 201


def test_a_plugin_with_no_approved_version_is_not_found(admin_client, installation, superadmin):
    from tests.plugins_tests.conftest import upload_file
    from tests.plugins_tests.package_builder import build_package

    data = build_package()
    installation.upload(upload_file(data), len(data), superadmin)

    unknown = admin_client.post(_url(identifier="nothing"))
    waiting = admin_client.post(_url())

    assert (unknown.status_code, unknown.json()["errors"][0]["code"]) == (404, "plugin_not_found")
    assert (waiting.status_code, waiting.json()["errors"][0]["code"]) == (404, "plugin_not_found")


@pytest.mark.parametrize("state", [PluginState.MAINTENANCE, PluginState.UNINSTALLING, PluginState.FAILED])
def test_a_plugin_that_is_not_running_cannot_be_added(admin_client, weather, state):
    Plugin.objects.filter(pk=weather.pk).update(state=state)

    response = admin_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_not_running")
    assert not PluginGrant.objects.exists()


@pytest.mark.parametrize("state", [GrantState.ACTIVE, GrantState.SUSPENDED, GrantState.INSTALL_FAILED])
def test_an_organization_with_a_grant_in_any_state_cannot_add_it_again(admin_client, weather, acme, grant_to, state):
    grant_to(weather, acme, state=state)

    response = admin_client.post(_url())

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_already_granted")
    assert PluginGrant.objects.count() == 1


def test_nobody_adds_a_plugin_to_a_deactivated_organization(superadmin_in, admin_client, acme, weather):
    acme.is_active = False
    acme.save(update_fields=["is_active"])

    for client in (superadmin_in(acme), admin_client):
        response = client.post(_url())
        assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "organization_deactivated")
    assert not PluginGrant.objects.exists()


# ---- remove and the removal preview ----


def test_removing_suspends_the_organization_s_grant_with_cause_organization(
    client_as, admin_acme, acme, weather_backend, service_account_key, monkeypatch, django_capture_on_commit_callbacks,
    settings,
):
    settings.PLUGINS_GRACE_PERIOD_DAYS = "12"
    plugin = weather_backend()
    service_account_key(plugin, acme)
    grant = _grant(plugin, acme)
    stopped = []
    monkeypatch.setattr(
        "plugins.lifecycle.suspension_service.SuspendedRunStopper.stop_for",
        lambda self, **kwargs: stopped.append(kwargs),
    )
    before = timezone.now()

    with django_capture_on_commit_callbacks(execute=True):
        response = _in_org(client_as(admin_acme), acme).post(_url(REMOVE))

    assert response.status_code == 200, response.content
    body = response.json()
    assert (body["status"], body["grant"]["state"], body["grant"]["suspension_cause"]) == (
        "suspended",
        "suspended",
        "organization",
    )
    assert body["actions"] == ["resume"]
    grant.refresh_from_db()
    assert (grant.state, grant.suspension_cause) == (GrantState.SUSPENDED, SuspensionCause.ORGANIZATION)
    assert before + grace_period() <= grant.purge_after <= timezone.now() + grace_period()
    assert grace_period().days == 12
    assert not PluginServiceAccountKey.objects.filter(service_account__grant=grant, revoked_at__isnull=True).exists()
    assert stopped == [{"organization_id": acme.pk, "grant_id": grant.pk, "plugin_identifier": "weather"}]
    event = PluginActivityEvent.objects.get(action=ActivityAction.GRANT_SUSPENDED)
    assert (event.actor_kind, event.detail["cause"]) == ("member", "organization")


def test_the_removal_preview_is_the_admin_s_suspend_preview_of_the_organization_s_grant(
    admin_client, superadmin_client, weather, acme, grant_to
):
    grant = grant_to(weather, acme)

    response = admin_client.get(_url(PREVIEW))
    admin_preview = superadmin_client.get(f"/api/admin/plugins/weather/grants/{grant.pk}/suspend-preview/").json()

    assert response.status_code == 200, response.content
    organization_preview = response.json()
    # Computed from now, a moment apart.
    assert organization_preview.pop("data_kept_until") and admin_preview.pop("data_kept_until")
    assert organization_preview == admin_preview


def test_the_removal_preview_names_only_what_the_caller_may_read(
    client_as, admin_acme, limited_admin, custom_role_user, acme, weather, grant_to
):
    grant = grant_to(weather, acme)
    own(flow(acme, "Weather forecast"), grant)
    owned_config = llm_config(acme, "Weather summaries")
    own(owned_config, grant)
    DefaultModels.objects.create(org=acme, agent_fcm_llm_config=owned_config)
    blind_admin = custom_role_user(
        acme, "blind-admin-xorg@example.com", {ResourceType.ORGANIZATIONS: Permission.READ | Permission.UPDATE}
    )

    full = _in_org(client_as(admin_acme), acme).get(_url(PREVIEW)).json()
    reads_flows = _in_org(client_as(limited_admin), acme).get(_url(PREVIEW)).json()
    blind = _in_org(client_as(blind_admin), acme).get(_url(PREVIEW))

    assert full["flows"]["plugin"]["total"] == 1
    assert [item["name"] for item in full["flows"]["plugin"]["items"]] == ["Weather forecast"]
    assert full["default_models"][0]["config"]["name"] == "Weather summaries"
    assert reads_flows["flows"]["plugin"]["items"][0]["name"] == "Weather forecast"
    assert blind.status_code == 200
    body = blind.json()
    assert body["flows"]["plugin"] == {"total": 1, "items": []}
    assert body["flows"]["organization"]["items"] == [] and body["running_sessions"]["items"] == []
    assert body["triggers"]["items"] == [] and body["realtime_agents"]["items"] == []
    assert body["voice_channels"]["items"] == [] and body["default_models"] == []
    assert body["owned_resources"] == full["owned_resources"]
    assert "Weather forecast" not in blind.content.decode() and "Weather summaries" not in blind.content.decode()


@pytest.mark.parametrize("state", [GrantState.SUSPENDED, GrantState.PURGING])
def test_a_grant_that_is_already_suspended_or_being_deleted_cannot_be_removed(admin_client, weather, acme, grant_to, state):
    grant_to(weather, acme, state=state)

    response = admin_client.post(_url(REMOVE))

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "grant_not_suspendable")


@pytest.mark.parametrize("user", ["member_only", "viewer_only"])
@pytest.mark.parametrize("action", [REMOVE, PREVIEW, RESUME])
def test_a_role_without_organizations_update_cannot_remove_preview_or_resume(
    request, client_as, acme, weather, grant_to, user, action
):
    grant = grant_to(weather, acme)
    if action == RESUME:
        PluginGrant.objects.filter(pk=grant.pk).update(
            state=GrantState.SUSPENDED, suspension_cause=SuspensionCause.ORGANIZATION
        )

    response = _call(_in_org(client_as(request.getfixturevalue(user)), acme), action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "permission_denied")
    grant_state = PluginGrant.objects.values_list("state", flat=True).get(pk=grant.pk)
    assert grant_state == (GrantState.SUSPENDED if action == RESUME else GrantState.ACTIVE)


# ---- resume ----


def test_an_org_admin_adds_back_a_plugin_removed_from_the_organization(admin_client, weather, acme):
    assert admin_client.post(_url()).status_code == 201
    assert admin_client.post(_url(REMOVE)).status_code == 200

    response = admin_client.post(_url(RESUME))

    assert response.status_code == 200, response.content
    assert (response.json()["status"], response.json()["grant"]) == (
        "added",
        {"state": "active", "suspension_cause": None, "suspended_at": None, "purge_after": None},
    )
    resumed = PluginActivityEvent.objects.get(action=ActivityAction.GRANT_RESUMED)
    assert (resumed.actor_kind, resumed.detail["cause"]) == ("member", "organization")


def test_a_superadmin_s_suspension_binds_the_org_admin_and_only_a_superadmin_resumes_it(
    admin_client, superadmin_client, superadmin_in, weather, acme, grant_to
):
    grant = grant_to(weather, acme)
    assert superadmin_client.post(f"/api/admin/plugins/weather/grants/{grant.pk}/suspend/").status_code == 200

    refused = admin_client.post(_url(RESUME))
    removal = admin_client.post(_url(REMOVE))
    resumed = superadmin_in(acme).post(_url(RESUME))

    assert (refused.status_code, refused.json()["errors"][0]["code"]) == (409, "grant_suspended_by_superadmin")
    assert (removal.status_code, removal.json()["errors"][0]["code"]) == (409, "grant_not_suspendable")
    assert resumed.status_code == 200, resumed.content
    grant.refresh_from_db()
    assert grant.state == GrantState.ACTIVE


def test_a_superadmin_s_removal_through_the_store_binds_the_org_admin(
    admin_client, superadmin_in, weather, acme, grant_to
):
    grant = grant_to(weather, acme)

    removed = superadmin_in(acme).post(_url(REMOVE))
    refused = admin_client.post(_url(RESUME))

    assert removed.status_code == 200, removed.content
    assert removed.json()["grant"]["suspension_cause"] == "grant"
    assert (refused.status_code, refused.json()["errors"][0]["code"]) == (409, "grant_suspended_by_superadmin")
    grant.refresh_from_db()
    assert (grant.state, grant.suspension_cause) == (GrantState.SUSPENDED, SuspensionCause.GRANT)
    assert superadmin_in(acme).post(_url(RESUME)).status_code == 200


def test_the_admin_resumes_a_grant_removed_from_the_organization(admin_client, superadmin_client, weather, acme):
    assert admin_client.post(_url()).status_code == 201
    assert admin_client.post(_url(REMOVE)).status_code == 200
    grant = _grant(weather, acme)

    response = superadmin_client.post(f"/api/admin/plugins/weather/grants/{grant.pk}/resume/")

    assert response.status_code == 200, response.content
    grant.refresh_from_db()
    assert (grant.state, grant.suspension_cause) == (GrantState.ACTIVE, None)
    assert PluginActivityEvent.objects.get(action=ActivityAction.GRANT_RESUMED).actor_kind == "superadmin"


def test_the_admin_s_suspension_still_writes_cause_grant(superadmin_client, weather, acme, grant_to):
    grant = grant_to(weather, acme)

    superadmin_client.post(f"/api/admin/plugins/weather/grants/{grant.pk}/suspend/")

    grant.refresh_from_db()
    assert grant.suspension_cause == SuspensionCause.GRANT
    assert PluginActivityEvent.objects.get(action=ActivityAction.GRANT_SUSPENDED).actor_kind == "superadmin"


def test_a_grant_suspended_by_an_uninstall_cannot_be_resumed_from_the_organization(
    admin_client, superadmin_client, superadmin_in, weather, acme, grant_to
):
    grant_to(weather, acme)
    assert superadmin_client.post("/api/admin/plugins/weather/uninstall/").status_code == 200

    for client in (admin_client, superadmin_in(acme)):
        response = client.post(_url(RESUME))
        assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "plugin_uninstalling")


def test_a_grant_that_is_not_suspended_cannot_be_resumed(admin_client, weather, acme, grant_to):
    grant_to(weather, acme)

    response = admin_client.post(_url(RESUME))

    assert (response.status_code, response.json()["errors"][0]["code"]) == (409, "grant_not_suspended")


def test_resuming_applies_the_ceiling_to_the_version_the_plugin_runs_now(
    client_as, limited_admin, acme, weather_backend
):
    plugin = weather_backend(access=WEATHER_ACCESS[:2])
    client = _in_org(client_as(limited_admin), acme)
    assert client.post(_url()).status_code == 201
    assert client.post(_url(REMOVE)).status_code == 200
    package = plugin.current_package
    package.manifest = {**package.manifest, "access": [*package.manifest["access"], WEATHER_ACCESS[2]]}
    package.save(update_fields=["manifest"])
    package_declared_access_bits.clear()

    response = client.post(_url(RESUME))

    assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "permission_escalation_denied")
    assert _grant(plugin, acme).state == GrantState.SUSPENDED


def test_resume_refuses_a_cause_outside_allowed_causes_and_changes_nothing(weather, acme, grant_to, superadmin, admin_acme):
    grant = grant_to(weather, acme)
    _suspend(grant, SuspensionCause.GRANT, superadmin)

    with pytest.raises(GrantSuspendedBySuperadminError), transaction.atomic():
        PluginSuspensionService().resume(
            "weather", grant.pk, admin_acme, allowed_causes=frozenset({SuspensionCause.ORGANIZATION})
        )

    grant.refresh_from_db()
    assert (grant.state, grant.suspension_cause) == (GrantState.SUSPENDED, SuspensionCause.GRANT)
    assert not PluginActivityEvent.objects.filter(action=ActivityAction.GRANT_RESUMED).exists()


# ---- another organization's grant ----


@pytest.mark.parametrize("action", [REMOVE, RESUME, PREVIEW])
def test_another_organization_s_grant_is_never_reached(admin_client, weather, beta, grant_to, action):
    grant = grant_to(weather, beta)
    if action == RESUME:
        PluginGrant.objects.filter(pk=grant.pk).update(
            state=GrantState.SUSPENDED, suspension_cause=SuspensionCause.ORGANIZATION, suspended_at=timezone.now()
        )
    before = PluginGrant.objects.values("state", "suspended_at", "suspension_cause").get(pk=grant.pk)

    response = _call(admin_client, action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (404, "grant_not_found")
    assert PluginGrant.objects.values("state", "suspended_at", "suspension_cause").get(pk=grant.pk) == before


def test_another_organization_s_grant_does_not_stop_mine_from_adding_it(admin_client, weather, acme, beta, grant_to):
    grant_to(weather, beta)

    response = admin_client.post(_url())

    assert response.status_code == 201, response.content
    assert set(PluginGrant.objects.values_list("org_id", flat=True)) == {acme.pk, beta.pk}


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_naming_an_organization_the_caller_is_not_in_is_refused_and_writes_nothing(
    client_as, admin_acme, beta, weather, action, smtp_relay
):
    response = _call(_in_org(client_as(admin_acme), beta), action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "org_membership_required")
    assert not PluginGrant.objects.exists()


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_every_org_endpoint_needs_an_organization(client_as, admin_acme, weather, action):
    response = _call(client_as(admin_acme), action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (400, "org_context_required")


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_a_superadmin_naming_an_unknown_organization_gets_not_found(client_as, superadmin, weather, action):
    client = client_as(superadmin)
    client.credentials(HTTP_X_ORGANIZATION_ID="999999")

    response = _call(client, action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (404, "organization_not_found")


# ---- credentials ----


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_anonymous_callers_must_log_in(anonymous_client, acme, weather, action):
    response = _call(_in_org(anonymous_client, acme), action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (401, "not_authenticated")


@pytest.mark.parametrize("key_type", ["user key", "system key"])
@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_api_keys_are_refused(issue_api_key, admin_acme, acme, weather, key_type, action, smtp_relay):
    raw_key, _ = issue_api_key(user=admin_acme, org=acme) if key_type == "user key" else issue_api_key()
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.pk))

    response = _call(client, action)

    assert (response.status_code, response.json()["errors"][0]["code"]) == (403, "permission_denied")
    assert not PluginGrant.objects.exists()


@pytest.mark.parametrize("action", [ADD, REQUEST])
def test_a_plugin_service_account_key_is_never_read(weather_client, acme, action):
    response = _call(weather_client, action)

    assert response.status_code == 401
    assert PluginGrant.objects.count() == 1  # the key's own grant, made by the fixture


@pytest.mark.parametrize("action", ALL_ACTIONS)
def test_a_plugin_login_token_is_never_read(admin_acme, acme, weather, action):
    token = issue_plugin_login_token(user=admin_acme, org_id=acme.pk, grant_id=1, identifier="weather").token
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}", HTTP_X_ORGANIZATION_ID=str(acme.pk))

    assert _call(client, action).status_code == 401
    assert not PluginGrant.objects.exists()


def test_every_org_plugin_view_is_for_a_person_signed_in_and_reads_no_plugin_credential():
    views = [view for view in drf_views() if view.view_class.__module__ == "plugins.views.organization_plugins"]

    assert {view.route for view in views} == {
        "api/plugins/<str:identifier>/organization/",
        "api/plugins/<str:identifier>/organization/resume/",
        "api/plugins/<str:identifier>/organization/removal-preview/",
        "api/plugins/<str:identifier>/organization/remove/",
        "api/plugins/<str:identifier>/organization/requests/",
    }
    for view in views:
        assert PluginServiceAccountAuthentication not in view.authentication_classes, view.route
        assert view.authentication_classes == (JwtAuthentication, ApiKeyAuthentication), view.route
        assert view.permission_classes_by_action == {None: (IsAuthenticated, DenyApiKeyAuth)}, view.route
