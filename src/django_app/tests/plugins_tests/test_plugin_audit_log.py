"""Plugin log lines never carry a secret: a login code, verifier, token or cookie, a key or its hash,
a hook assertion or body, a verification phrase, a database password or a runtime file."""

import hashlib

import pytest
from plugins.audit import GrantChannel
from plugins.databases.database_records import app_password_of
from plugins.models import PluginDatabase, PluginGrant, PluginHookJob
from rest_framework.test import APIClient

from src.shared.models.plugin_nodes import HookInvocation
from tests.plugins_tests.conftest import service_account_client
from tests.plugins_tests.login_helpers import (
    STATE,
    WEATHER_ORIGIN,
    authorize,
    exchange,
    pkce_pair,
    redirect_parts,
    session_cookie,
)

pytestmark = pytest.mark.django_db

# ---- plugin login: ids only, never a code, verifier, token, cookie or state ----


def _lines(messages, prefix):
    return [message for message in messages if message.startswith(prefix)]


def _login_lines(messages):
    return [message for message in messages if message.startswith(("plugins.login.", "plugins.origin_refused"))]


def _assert_no_secret(lines, *secrets):
    assert lines
    for line in lines:
        for secret in secrets:
            assert secret not in line


@pytest.mark.usefixtures("login_platform")
def test_a_token_issued_logs_no_code_verifier_token_or_cookie(loginable_weather, grant_to, acme, member_only, log_messages):
    grant_to(loginable_weather, acme)
    client = APIClient()
    verifier, challenge = pkce_pair()
    cookie = session_cookie(member_only)
    _, result = redirect_parts(authorize(client, cookie=cookie, challenge=challenge))
    code = result["code"]

    response = exchange(client, code, verifier)

    token = response.json()["access_token"]
    _assert_no_secret(_login_lines(log_messages), code, verifier, challenge, token, STATE, cookie.partition("=")[2])


@pytest.mark.usefixtures("login_platform")
def test_an_origin_refusal_logs_none_of_the_request_s_credentials(member_only, log_messages):
    cookie = session_cookie(member_only)
    client = APIClient()
    client.credentials(HTTP_ORIGIN=WEATHER_ORIGIN, HTTP_AUTHORIZATION="Bearer bearer-secret")

    client.post(f"/api/auth/logout/?state={STATE}", HTTP_COOKIE=cookie)

    _assert_no_secret(_login_lines(log_messages), cookie.partition("=")[2], "bearer-secret", STATE)


# ---- service accounts and hooks ----


def test_service_account_and_hook_lines_never_carry_a_key_hash_assertion_or_body(
    weather_backend, service_account_key, acme, node_client, log_messages, superadmin_client, django_capture_on_commit_callbacks
):
    plugin = weather_backend(hooks={"install": True})
    superadmin_client.post("/api/admin/plugins/weather/grants/", {"organization_id": acme.pk}, format="json")
    # The minted keys are logged once their transaction commits.
    with django_capture_on_commit_callbacks(execute=True):
        key = service_account_key(plugin, acme)
    service_account_client("esp-" + "q" * 43, acme).get("/api/plugin-runtime/me/")
    job = PluginHookJob.objects.get()
    invocation = HookInvocation.model_validate_json(
        node_client.post(f"/api/plugin-nodes/self/hook-jobs/{job.pk}/claim/").content
    )
    node_client.post(
        f"/api/plugin-nodes/self/hook-jobs/{job.pk}/result/",
        {"attempt": 1, "outcome": "succeeded", "duration_ms": 42},
        format="json",
    )

    _assert_no_secret(log_messages, key, hashlib.sha256(key.encode()).hexdigest(), invocation.assertion, invocation.body)


# ---- suspension: names and ids, never a key ----


@pytest.mark.usefixtures("plugins_enabled")
def test_suspension_and_resume_never_log_a_key(
    weather_backend, service_account_key, acme, superadmin_client, log_messages, django_capture_on_commit_callbacks
):
    plugin = weather_backend()
    key = service_account_key(plugin, acme)
    grant = PluginGrant.objects.get(org=acme)

    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.post(f"/api/admin/plugins/weather/grants/{grant.pk}/suspend/")
    superadmin_client.post(f"/api/admin/plugins/weather/grants/{grant.pk}/resume/")

    _assert_no_secret(log_messages, key, hashlib.sha256(key.encode()).hexdigest())


@pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")
def test_uninstall_purge_and_deletion_log_no_phrase_key_or_password(
    database_plugin, service_account_key, acme, superadmin_client, log_messages, django_capture_on_commit_callbacks
):
    from tests.plugins_tests.conftest import mark_running

    plugin = mark_running(database_plugin(access=[], hooks={"install": False, "org_removed": True}))
    key = service_account_key(plugin, acme)
    grant = PluginGrant.objects.get(org=acme)
    grant_phrase = f"purge-weather-{acme.name}"

    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.post("/api/admin/plugins/weather/uninstall/")
        superadmin_client.post("/api/admin/plugins/weather/reinstall/")
        superadmin_client.delete(f"/api/admin/plugins/weather/grants/{grant.pk}/", {"verification_phrase": grant_phrase}, format="json")
        superadmin_client.delete("/api/admin/plugins/weather/", {"verification_phrase": "purge-weather"}, format="json")

    _assert_no_secret(_lines(log_messages, "plugins."), key, grant_phrase, "verification_phrase", app_password_of(PluginDatabase.objects.get()))


# ---- a plugin's database record: names only, never its password ----


@pytest.mark.usefixtures("plugins_enabled", "package_store", "spa_root")
def test_creating_a_database_record_never_logs_its_password(database_plugin, log_messages):
    # The fixture approves inside a captured transaction and runs its commit callbacks.
    database_plugin()

    record = PluginDatabase.objects.get()
    _assert_no_secret(log_messages, app_password_of(record), record.app_password_encrypted)


# ---- plugin development mode: ports, counts and reasons, never a key, a file or a secret ----


@pytest.mark.usefixtures("plugins_enabled", "development_mode", "development_host_unresolved")
def test_development_lines_never_carry_a_key_the_runtime_file_or_a_secret(
    weather_backend, service_account_key, acme, superadmin_client, log_messages, django_capture_on_commit_callbacks
):
    plugin = weather_backend()
    service_account_key(plugin, acme)
    secret_value = "token-for-the-forecast-provider-0123456789"
    url = "/api/admin/plugins/weather/development/"
    superadmin_client.patch(
        "/api/admin/plugins/weather/settings/", {"values": {"forecast_api_token": secret_value}}, format="json"
    )
    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.put(url, {"backend_port": 8001, "spa_port": 5173}, format="json")
        response = superadmin_client.post(f"{url}runtime-file/")
        superadmin_client.get(url)
    runtime_file = response.content.decode()
    key = response.json()["service_accounts"][str(acme.pk)]["key"]
    service_account_client(key, acme).get("/api/plugin-runtime/me/")
    with django_capture_on_commit_callbacks(execute=True):
        superadmin_client.delete(url)

    _assert_no_secret(log_messages, key, hashlib.sha256(key.encode()).hexdigest(), key[12:], secret_value, runtime_file)
