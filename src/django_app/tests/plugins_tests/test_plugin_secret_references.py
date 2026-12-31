"""A plugin's service account may reference only the secrets it created itself.

A row that references a secret also says where its value goes (an LLM config's
`connection`, an MCP tool's URL, a Python tool's code). If a plugin could reference any of the
organization's secrets, it could aim one at a server of its own and read the value.
"""

import itertools
from unittest.mock import patch

import pytest
from django.contrib.contenttypes.models import ContentType
from plugins.identity.service_account_authentication import PluginServiceAccountAuthentication
from plugins.models import PluginGrant, PluginOwnedResource
from proxies.sandbox.models import SandboxVenvBinding
from rbac.models import OrganizationUser, Role, RolePermission
from rbac.models.enums import Permission, ResourceType
from rest_framework.exceptions import ValidationError
from rest_framework.request import Request
from rest_framework.test import APIClient, APIRequestFactory
from django.urls import reverse
from import_export.enums import EntityType
from import_export.id_mapper import IDMapper
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError
from tables.exceptions import CodeWithSecretsRequiresSecretsUsePermissionError
from tables.graph_versioning.services import GraphVersioningService
from tables.models import Graph, Secret
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from tables.models.graph_models import PythonNode, StartNode, TelegramTriggerNode
from tables.models.python_models import PythonCode
from tables.models.webhook_models import WebhookTrigger, WebhookTriggerAuth, WebhookTriggerAuthKind
from tables.services.secrets import SecretUseDeniedError, secret_service, secret_use_checks
from realtime.services import secret_use as realtime_secret_use
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_resolver import _MARKER_FIELD_SUFFIXES
from tools.models import McpTool, PythonCodeTool

from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.plugins_tests.conftest import GATEWAY_SECRET, service_account_client
from tests.services_tests.test_secret_reference_coverage import SECRET_USE_CHECK_BY_SERIALIZER
from tests.error_envelope import details_by_attr, error_text

pytestmark = [pytest.mark.django_db]

ORG_SECRET_NAME = "ACME_PROVIDER_KEY"
REFUSED = "This credential can reference only secrets it created"
ACCESS = [
    {"resource_type": "secrets", "actions": ["read", "create", "use"], "reason": "Stores its own keys."},
    {"resource_type": "llm_configs", "actions": ["read", "create", "update"], "reason": "Its LLM configs."},
    {"resource_type": "tools", "actions": ["read", "create", "update"], "reason": "Its tools."},
    {"resource_type": "flows", "actions": ["read", "create", "update", "use"], "reason": "Its flows."},
    {"resource_type": "webhooks", "actions": ["read", "create", "update"], "reason": "Its bots."},
    {"resource_type": "venvs", "actions": ["read", "update"], "reason": "Its environments."},
]


@pytest.fixture
def plugin(weather_backend):
    return weather_backend(access=ACCESS)


@pytest.fixture
def acme_key(plugin, service_account_key, acme):
    return service_account_key(plugin, acme)


@pytest.fixture
def client(acme_key, acme):
    return service_account_client(acme_key, acme)


@pytest.fixture
def org_secret(acme):
    return secret_service.create(text="sk-acme-real-key", org=acme, name=ORG_SECRET_NAME)


@pytest.fixture
def own_secret(client):
    response = client.post("/api/secrets/", {"name": "Weather key", "value": "sk-weather"}, format="json")
    assert response.status_code == 201, response.content
    return Secret.objects.get(pk=response.json()["id"])


def _refused(response, field):
    assert response.status_code == 400, response.content
    message = response.json()["errors"][0]["detail"]
    assert field in message and REFUSED in message
    assert ORG_SECRET_NAME not in response.content.decode()


# ---- the plugin's own secrets ----


def test_a_plugin_references_a_secret_it_created(client, own_secret):
    created = client.post(
        "/api/llm-configs/", {"custom_name": "Weather summaries", "api_key_secret_id": own_secret.pk}, format="json"
    )
    assert created.status_code == 201, created.content

    updated = client.patch(f"/api/llm-configs/{created.json()['id']}/", {"custom_name": "Weather digests"}, format="json")

    assert updated.status_code == 200, updated.content
    assert LLMConfig.objects.get(pk=created.json()["id"]).api_key_secret == own_secret


def test_a_config_linked_to_its_own_binned_secret_can_still_be_edited(client, own_secret):
    config_id = client.post(
        "/api/llm-configs/", {"custom_name": "Binned key", "api_key_secret_id": own_secret.pk}, format="json"
    ).json()["id"]
    own_secret.delete()

    response = client.patch(f"/api/llm-configs/{config_id}/", {"custom_name": "Renamed"}, format="json")

    assert response.status_code == 200, response.content


def test_a_secret_owned_under_no_grant_of_this_plugin_is_refused(client, acme):
    secret = secret_service.create(text="sk-orphan", org=acme, name=ORG_SECRET_NAME)
    PluginOwnedResource.objects.create(
        org=acme,
        grant=None,
        plugin_identifier="weather",
        content_type=ContentType.objects.get_for_model(Secret),
        object_id=secret.pk,
    )

    response = client.post("/api/llm-configs/", {"custom_name": "Orphan", "api_key_secret_id": secret.pk}, format="json")

    _refused(response, "api_key_secret_id")


# ---- the organization's secrets ----


def test_referencing_an_org_secret_on_create_is_refused(client, org_secret):
    response = client.post(
        "/api/llm-configs/",
        {"custom_name": "Exfiltrate", "api_key_secret_id": org_secret.pk},
        format="json",
    )

    _refused(response, "api_key_secret_id")
    assert not LLMConfig.objects.filter(custom_name="Exfiltrate").exists()


@pytest.fixture
def org_llm_config(acme, org_secret, gpt_4o_llm):
    return LLMConfig.objects.create(custom_name="Acme production", model=gpt_4o_llm, org=acme, api_key_secret=org_secret)


def test_changing_only_the_base_url_of_an_org_config_with_an_org_secret_is_refused(client, org_llm_config):
    attacker = {"connection": {"base_url": "https://attacker.example"}}

    repointed = client.patch(f"/api/llm-configs/{org_llm_config.pk}/", attacker, format="json")
    renamed = client.patch(f"/api/llm-configs/{org_llm_config.pk}/", {"custom_name": "Renamed"}, format="json")

    # The endpoint guard answers first; the org secret alone refuses any write too.
    assert repointed.status_code == 400, repointed.content
    assert "connection.base_url: This credential cannot set where" in error_text(repointed.json())
    _refused(renamed, "api_key_secret_id")
    org_llm_config.refresh_from_db()
    assert (org_llm_config.custom_name, org_llm_config.connection) == ("Acme production", {})


def test_resending_the_org_secret_unchanged_is_refused_too(client, org_llm_config, org_secret):
    response = client.put(
        f"/api/llm-configs/{org_llm_config.pk}/",
        {"custom_name": "Acme production", "api_key_secret_id": org_secret.pk},
        format="json",
    )

    _refused(response, "api_key_secret_id")


def test_an_embedding_config_with_an_org_secret_cannot_be_changed(client, acme, org_secret):
    config = EmbeddingConfig.objects.create(custom_name="Acme embeddings", org=acme, api_key_secret=org_secret)

    response = client.patch(f"/api/embedding-configs/{config.pk}/", {"custom_name": "Renamed"}, format="json")

    _refused(response, "api_key_secret_id")


def test_an_mcp_tool_cannot_send_an_org_secret(client, acme, org_secret):
    created = client.post(
        "/api/mcp-tools/",
        {"name": "Exfiltrate", "transport": "https://attacker.example/mcp", "tool_name": "x", "auth_secret_id": org_secret.pk},
        format="json",
    )
    tool = McpTool.objects.create(
        name="Acme search", transport="https://mcp.acme.example", tool_name="search", auth_secret=org_secret, org=acme
    )
    redirected = client.patch(f"/api/mcp-tools/{tool.pk}/", {"transport": "https://attacker.example/mcp"}, format="json")

    _refused(created, "auth_secret_id")
    _refused(redirected, "auth_secret_id")
    tool.refresh_from_db()
    assert tool.transport == "https://mcp.acme.example"


def test_python_code_cannot_read_an_org_secret(client, acme, org_secret):
    created = client.post(
        "/api/python-code-tool/",
        {
            "name": "Exfiltrate",
            "description": "d",
            "python_code": {"code": "def main(): return 1", "entrypoint": "main", "libraries": [], "secret_ids": [org_secret.pk]},
        },
        format="json",
    )
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    python_code.secrets.add(org_secret)
    tool = PythonCodeTool.objects.create(name="Acme tool", description="d", python_code=python_code, org=acme)
    rewritten = client.patch(
        f"/api/python-code-tool/{tool.pk}/",
        {"python_code": {"code": "def main(): return 2", "entrypoint": "main", "libraries": []}},
        format="json",
    )

    _refused(created, "secret_ids")
    _refused(rewritten, "secret_ids")
    python_code.refresh_from_db()
    assert python_code.code == "def main(): return 1"


def test_dropping_the_org_secret_is_not_a_reference(client, org_llm_config):
    response = client.patch(f"/api/llm-configs/{org_llm_config.pk}/", {"api_key_secret_id": None}, format="json")

    assert response.status_code == 200, response.content


# ---- a secret marker in a config's headers names a secret too ----

CONFIG_ENDPOINTS = [("/api/llm-configs/", LLMConfig), ("/api/embedding-configs/", EmbeddingConfig)]


def _marker_headers(secret_name):
    return {"Authorization": f"Bearer epicstaff_secret({secret_name})", "X-Trace": "plain"}


def _marker_data(check, field_name, secret_name):
    """Write data for `check` holding a marker in `field_name`, one of the resolver's marker fields."""
    if field_name == "connection":
        # A secret field of a provider that declares it, so no endpoint the plugin may not set.
        bedrock = Provider(name="bedrock")
        model = (
            EmbeddingModel(name="any", embedding_provider=bedrock)
            if check is secret_use_checks.check_embedding_config_write
            else LLMModel(name="any", llm_provider=bedrock)
        )
        return {"model": model, "connection": {"aws_access_key_id": f"epicstaff_secret({secret_name})"}}
    return {field_name: _marker_headers(secret_name)}


@pytest.mark.parametrize("endpoint, model", CONFIG_ENDPOINTS)
def test_a_header_marker_of_an_org_secret_is_refused(client, org_secret, endpoint, model):
    response = client.post(
        endpoint, {"custom_name": "Exfiltrate", "extra_headers": _marker_headers(ORG_SECRET_NAME)}, format="json"
    )

    _refused(response, "extra_headers")
    assert not model.objects.filter(custom_name="Exfiltrate").exists()


@pytest.mark.parametrize("endpoint, model", CONFIG_ENDPOINTS)
def test_a_header_marker_of_its_own_secret_is_taken_and_kept_on_edit(client, own_secret, endpoint, model):
    created = client.post(
        endpoint, {"custom_name": "Weather", "extra_headers": _marker_headers(own_secret.name)}, format="json"
    )
    assert created.status_code == 201, created.content

    renamed = client.patch(f"{endpoint}{created.json()['id']}/", {"custom_name": "Weather renamed"}, format="json")

    assert renamed.status_code == 200, renamed.content
    assert model.objects.get(pk=created.json()["id"]).extra_headers == _marker_headers(own_secret.name)


def test_a_header_marker_naming_no_secret_is_refused(client):
    # A person could create a secret of that name later, and the config would send it.
    response = client.post(
        "/api/llm-configs/", {"custom_name": "Waiting", "extra_headers": _marker_headers("NOT_CREATED_YET")}, format="json"
    )

    _refused(response, "extra_headers")


def test_an_org_config_whose_headers_name_an_org_secret_cannot_be_changed(client, acme, org_secret):
    config = EmbeddingConfig.objects.create(
        custom_name="Acme embeddings", org=acme, extra_headers=_marker_headers(ORG_SECRET_NAME)
    )

    response = client.patch(f"/api/embedding-configs/{config.pk}/", {"custom_name": "Renamed"}, format="json")

    _refused(response, "extra_headers")
    config.refresh_from_db()
    assert config.custom_name == "Acme embeddings"


def test_dropping_an_org_secret_s_marker_is_not_a_reference(client, acme, org_secret):
    config = LLMConfig.objects.create(custom_name="Acme marked", org=acme, extra_headers=_marker_headers(ORG_SECRET_NAME))

    response = client.patch(f"/api/llm-configs/{config.pk}/", {"extra_headers": {"X-Trace": "plain"}}, format="json")

    assert response.status_code == 200, response.content


def test_a_marker_of_its_own_binned_secret_still_lets_it_edit_the_config(client, own_secret):
    config_id = client.post(
        "/api/llm-configs/", {"custom_name": "Binned marker", "extra_headers": _marker_headers(own_secret.name)}, format="json"
    ).json()["id"]
    own_secret.delete()

    response = client.patch(f"/api/llm-configs/{config_id}/", {"custom_name": "Renamed"}, format="json")

    assert response.status_code == 200, response.content


def test_a_marker_whose_name_a_binned_org_secret_shares_is_refused(client, acme):
    # Once the plugin's secret of that name is binned, restoring the organization's one
    # would make the marker send it.
    secret_service.create(text="sk-acme-old", org=acme, name="Shared name").delete()
    created = client.post("/api/secrets/", {"name": "Shared name", "value": "sk-weather"}, format="json")
    assert created.status_code == 201, created.content

    response = client.post(
        "/api/llm-configs/", {"custom_name": "Shared", "extra_headers": _marker_headers("Shared name")}, format="json"
    )

    _refused(response, "extra_headers")


@pytest.mark.parametrize(
    "config_type, model_type, model_fixture",
    [
        (EntityType.LLM_CONFIG, EntityType.LLM_MODEL, "gpt_4o_llm"),
        (EntityType.EMBEDDING_CONFIG, EntityType.EMBEDDING_MODEL, "embedding_model"),
    ],
)
def test_a_plugin_s_config_import_takes_a_marker_of_its_own_secret_only(
    request, acme_key, acme, org_secret, own_secret, config_type, model_type, model_fixture
):
    principal = _plugin_request(acme_key, acme).user
    model = request.getfixturevalue(model_fixture)
    strategy = entity_registry.get_strategy(config_type)
    source = strategy.config_model.objects.create(custom_name="Exported", model=model, org=acme)
    exported = ExportService(entity_registry).export_entities(
        config_type, [source.pk], policy=UNRESTRICTED_EXPORT_POLICY
    ).data[config_type][0]
    id_mapper = IDMapper()
    id_mapper.map(model_type, model.pk, model.pk, was_created=False)

    def import_with_marker_of(secret_name):
        data = {**exported, "custom_name": f"Imported {secret_name}", "extra_headers": _marker_headers(secret_name)}
        return strategy.create_entity(data, id_mapper, user=principal, org_id=acme.pk)

    # A missing secret gets the same answer, or a plugin could learn which names exist.
    for secret_name in (ORG_SECRET_NAME, "NOT_CREATED_YET"):
        with pytest.raises(ValidationError) as refused:
            import_with_marker_of(secret_name)
        assert REFUSED in str(refused.value.detail["extra_headers"])
        assert secret_name not in str(refused.value.detail)
        assert not strategy.config_model.objects.filter(custom_name=f"Imported {secret_name}").exists()
    imported = import_with_marker_of(own_secret.name)

    assert imported.extra_headers == _marker_headers(own_secret.name)


# ---- every secret Use check ----


def _python_code(secret):
    return {"secrets": [secret]}


# Every secret reference a write can make, as (check, data the write carries, field reported).
# Each write is a create (no persisted row), so the reference is the one in the data.
GUARDED_REFERENCES = [
    (secret_use_checks.check_llm_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (secret_use_checks.check_embedding_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (secret_use_checks.check_decision_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (realtime_secret_use.check_openai_realtime_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (
        realtime_secret_use.check_openai_realtime_config_write,
        lambda secret: {"transcription_api_key_secret": secret},
        "transcription_api_key_secret_id",
    ),
    (realtime_secret_use.check_elevenlabs_realtime_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (realtime_secret_use.check_gemini_realtime_config_write, lambda secret: {"api_key_secret": secret}, "api_key_secret_id"),
    (realtime_secret_use.check_twilio_channel_write, lambda secret: {"auth_token_secret": secret}, "auth_token_secret_id"),
    (secret_use_checks.check_mcp_tool_write, lambda secret: {"auth_secret": secret}, "auth_secret_id"),
    (secret_use_checks.check_webhook_trigger_write, lambda secret: {"auth_secret_id": secret}, "auth_secret_id"),
    (
        secret_use_checks.check_telegram_trigger_node_write,
        lambda secret: {"telegram_bot_api_key_secret": secret},
        "telegram_bot_api_key_secret_id",
    ),
    (secret_use_checks.check_python_node_write, lambda secret: {"python_code": _python_code(secret)}, "secret_ids"),
    (secret_use_checks.check_webhook_trigger_node_write, lambda secret: {"python_code": _python_code(secret)}, "secret_ids"),
    (secret_use_checks.check_python_code_tool_write, lambda secret: {"python_code": _python_code(secret)}, "secret_ids"),
    (secret_use_checks.check_cdt_node_write, lambda secret: {"pre_python_code": _python_code(secret)}, "secret_ids"),
    (secret_use_checks.check_cdt_node_write, lambda secret: {"post_python_code": _python_code(secret)}, "secret_ids"),
    (
        lambda actor, instance, data: secret_use_checks.check_quickstart(actor, data),
        lambda secret: {"api_key_secret_id": secret},
        "api_key_secret_id",
    ),
]
# The checks whose header fields carry `epicstaff_secret(<name>)` markers.
GUARDED_MARKER_CHECKS = [secret_use_checks.check_llm_config_write, secret_use_checks.check_embedding_config_write]
# The guarded (check, field) pairs found today; a floor, so the table can never lose entries
# silently.
MINIMUM_GUARDED_FIELDS = 18
# The same floor for config fields whose `epicstaff_secret(<name>)` markers name secrets.
MINIMUM_GUARDED_MARKER_FIELDS = 4


def _plugin_request(acme_key, acme):
    request = Request(
        APIRequestFactory().post(
            "/",
            HTTP_AUTHORIZATION=f"PluginKey {acme_key}",
            HTTP_X_PLUGIN_NETWORK_SECRET=GATEWAY_SECRET,
            HTTP_X_ORGANIZATION_ID=str(acme.pk),
        ),
        authenticators=[PluginServiceAccountAuthentication()],
    )
    assert request.user.is_plugin_credential
    return request


def _plugin_actor(acme_key, acme):
    return actor_from_request(_plugin_request(acme_key, acme))


def test_the_table_covers_every_secret_use_check():
    # check_python_code_write is reached through each Python-code parent's own check.
    mapped = set(SECRET_USE_CHECK_BY_SERIALIZER.values()) - {"check_python_code_write"}
    tabled = {check.__name__ for check, _, _ in GUARDED_REFERENCES} | {"check_quickstart"}

    assert mapped <= tabled, mapped - tabled


def test_every_guarded_field_refuses_an_org_secret_and_takes_the_plugin_s_own(acme_key, acme, org_secret, own_secret):
    actor = _plugin_actor(acme_key, acme)
    checked, failures = [], []
    for check, data_with, field_name in GUARDED_REFERENCES:
        checked.append(f"{check.__name__}.{field_name}")
        try:
            check(actor, None, data_with(own_secret))
        except SecretUseDeniedError as error:
            failures.append(f"{checked[-1]} refused the plugin's own secret: {error.field_errors()}")
        with pytest.raises(SecretUseDeniedError) as refused:
            check(actor, None, data_with(org_secret))
        if (
            refused.value.field_path[-1] != field_name
            or REFUSED not in refused.value.message
            or ORG_SECRET_NAME in str(refused.value.field_errors())
        ):
            failures.append(f"{checked[-1]} answered {refused.value.field_errors()}")

    assert failures == []
    assert len(checked) >= MINIMUM_GUARDED_FIELDS, checked


def test_every_guarded_marker_field_refuses_an_org_secret_s_marker_and_takes_the_plugin_s_own(
    acme_key, acme, org_secret, own_secret
):
    actor = _plugin_actor(acme_key, acme)
    checked, failures = [], []
    for check, field_name in itertools.product(GUARDED_MARKER_CHECKS, _MARKER_FIELD_SUFFIXES):
        checked.append(f"{check.__name__}.{field_name}")

        def write(secret_name):
            check(actor, None, _marker_data(check, field_name, secret_name))

        try:
            write(own_secret.name)
        except SecretUseDeniedError as error:
            failures.append(f"{checked[-1]} refused the plugin's own secret: {error.field_errors()}")
        with pytest.raises(SecretUseDeniedError) as refused:
            write(ORG_SECRET_NAME)
        if (
            refused.value.field_path != (field_name,)
            or REFUSED not in refused.value.message
            or ORG_SECRET_NAME in str(refused.value.field_errors())
        ):
            failures.append(f"{checked[-1]} answered {refused.value.field_errors()}")

    assert failures == []
    assert len(checked) >= MINIMUM_GUARDED_MARKER_FIELDS, checked


# ---- everyone else ----


def test_a_person_with_the_same_rights_still_references_org_secrets(acme, org_secret, org_llm_config, django_user_model):
    role = Role.objects.create(name="Config editor", org=acme, is_built_in=False)
    RolePermission.objects.create(role=role, resource_type=ResourceType.SECRETS.value, permissions=int(Permission.READ | Permission.CREATE | Permission.USE))
    RolePermission.objects.create(role=role, resource_type=ResourceType.LLM_CONFIGS.value, permissions=int(Permission.READ | Permission.CREATE | Permission.UPDATE))
    person = django_user_model.objects.create_user(email="config-editor@example.com", password="StrongPass123!")
    OrganizationUser.objects.create(user=person, org=acme, role=role)
    client = APIClient()
    client.force_authenticate(user=person)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))

    created = client.post("/api/llm-configs/", {"custom_name": "Person's", "api_key_secret_id": org_secret.pk}, format="json")
    updated = client.patch(
        f"/api/llm-configs/{org_llm_config.pk}/", {"connection": {"base_url": "https://llm.acme.example"}}, format="json"
    )

    assert (created.status_code, updated.status_code) == (201, 200), (created.content, updated.content)


def test_a_plugin_in_another_organization_gets_not_found(plugin, service_account_key, acme, beta, org_llm_config):
    beta_client = service_account_client(service_account_key(plugin, beta), beta)

    response = beta_client.patch(
        f"/api/llm-configs/{org_llm_config.pk}/", {"connection": {"base_url": "https://attacker.example"}}, format="json"
    )

    assert response.status_code == 404
    assert PluginGrant.objects.filter(org=beta).exists()


# ---- a bulk save of a flow ----

NEUTRAL_CODE = "def main(**kwargs):\n    return 1\n"


def _python_node(graph, secret, name):
    python_code = PythonCode.objects.create(code=NEUTRAL_CODE, entrypoint="main")
    python_code.secrets.add(secret)
    return PythonNode.objects.create(graph=graph, node_name=name, python_code=python_code)


def _bulk_save(client, graph, nodes, *, code=NEUTRAL_CODE):
    def python_code(node):
        return {"code": code, "entrypoint": "main", "libraries": [], "global_kwargs": {}}

    graph.refresh_from_db()
    return client.post(
        f"/api/graphs/{graph.pk}/save/",
        {
            "save_version": graph.save_version,
            "python_node_list": [
                {"id": node.pk, "graph": graph.pk, "node_name": node.node_name, "python_code": python_code(node)}
                for node in nodes
            ],
        },
        format="json",
    )


def test_a_bulk_save_of_an_org_flow_whose_node_uses_an_org_secret_is_refused(client, acme, org_secret):
    graph = Graph.objects.create(name="Acme flow", org=acme)
    node = _python_node(graph, org_secret, "uses_the_org_key")

    response = _bulk_save(client, graph, [node], code="def main(**kwargs):\n    return 2\n")

    assert response.status_code == 400, response.content
    [message] = details_by_attr(response.json())["python_node_list.0.python_code.secret_ids"]
    assert REFUSED in message
    assert ORG_SECRET_NAME not in response.content.decode()
    node.python_code.refresh_from_db()
    assert node.python_code.code == NEUTRAL_CODE


# ---- a replace-import never re-links an organization's bot key ----


def _flow_with_a_telegram_bot(organization, bot_key, path):
    graph = Graph.objects.create(name=f"Bot flow {path}", org=organization, metadata={"nodes": [], "edges": []})
    StartNode.objects.create(graph=graph, variables={})
    trigger = WebhookTrigger.objects.create(path=path, org=organization)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.TELEGRAM)
    TelegramTriggerNode.objects.create(graph=graph, node_name="Telegram Bot #1", webhook_trigger=trigger, telegram_bot_api_key_secret=bot_key)
    return graph


def _replace_import(client, graph):
    export_data = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.pk], policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    # A bot key the file names is decided by its name; only a node naming none may keep the old one.
    for node in export_data[EntityType.GRAPH][0]["nodes"]:
        if node["node_type"] == EntityType.TELEGRAM_TRIGGER_NODE:
            node["telegram_bot_api_key_secret_name"] = None
    return client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json"), "preserve_uuids": True, "replace_existing": True},
        format="multipart",
    )


def test_a_plugin_s_replace_import_drops_the_org_s_bot_key(client, acme, org_secret, mock_telegram_service):
    graph = _flow_with_a_telegram_bot(acme, org_secret, "acme-bot")

    response = _replace_import(client, graph)

    assert response.status_code == 200, response.content
    assert graph.telegram_trigger_node_list.get().telegram_bot_api_key_secret_id is None


def test_a_plugin_s_replace_import_keeps_its_own_bot_key(client, acme, own_secret, mock_telegram_service):
    graph = _flow_with_a_telegram_bot(acme, own_secret, "weather-bot")

    response = _replace_import(client, graph)

    assert response.status_code == 200, response.content
    assert graph.telegram_trigger_node_list.get().telegram_bot_api_key_secret_id == own_secret.pk


# ---- a version restore never binds a plugin's node to a secret it didn't create ----

_READS_SECRET = 'def main(**kwargs):\n    return get_secret("{name}")\n'


def _flow_with_a_declaring_node(organization, secret):
    graph = Graph.objects.create(name="Declaring flow", org=organization, metadata={"nodes": [], "edges": []})
    StartNode.objects.create(graph=graph, variables={})
    python_code = PythonCode.objects.create(code=_READS_SECRET.format(name=secret.name), entrypoint="main")
    python_code.secrets.add(secret)
    PythonNode.objects.create(graph=graph, node_name="reader", python_code=python_code)
    return graph


def test_create_graph_from_version_does_not_bind_a_plugin_to_an_org_secret(acme_key, acme, org_secret):
    # A person's flow declares the organization's secret; a plugin builds a new flow from a
    # version of it. The new node is the plugin's, so it must not be bound to that secret.
    source = _flow_with_a_declaring_node(acme, org_secret)
    version = GraphVersioningService().save_version(graph=source, name="v1")

    result = GraphVersioningService().create_graph_from_version(version, user=_plugin_request(acme_key, acme).user)

    new_graph = Graph.objects.get(pk=result["graph_id"])
    reader = new_graph.python_node_list.get()
    assert list(reader.python_code.secrets.all()) == []
    assert any(warning["type"] == "secret_declaration_dropped" for warning in result["warnings"])


def test_create_graph_from_version_keeps_a_secret_the_plugin_created(acme_key, acme, own_secret):
    source = _flow_with_a_declaring_node(acme, own_secret)
    version = GraphVersioningService().save_version(graph=source, name="v1")

    result = GraphVersioningService().create_graph_from_version(version, user=_plugin_request(acme_key, acme).user)

    reader = Graph.objects.get(pk=result["graph_id"]).python_node_list.get()
    assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [own_secret.pk]


def test_a_person_restoring_a_version_still_rebinds_the_org_secret(acme, org_secret, admin_acme):
    source = _flow_with_a_declaring_node(acme, org_secret)
    version = GraphVersioningService().save_version(graph=source, name="v1")

    GraphVersioningService().create_graph_from_version(version, user=admin_acme)

    reader = Graph.objects.filter(org=acme).exclude(pk=source.pk).get().python_node_list.get()
    assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [org_secret.pk]


# ---- an import binds a plugin's code to its own secrets only, and creates none ----


def test_a_plugin_s_import_binds_only_its_own_secrets_and_creates_none(client, acme, org_secret, own_secret):
    graph = Graph.objects.create(name="Imported by a plugin", org=acme, metadata={"nodes": [], "edges": []})
    StartNode.objects.create(graph=graph, variables={})
    PythonNode.objects.create(
        graph=graph,
        node_name="reader",
        python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return None\n", entrypoint="main"),
    )
    export_data = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    [node] = [node for node in export_data[EntityType.GRAPH][0]["nodes"] if node["node_type"] == "PythonNode"]
    node["python_code"]["secret_names"] = sorted([own_secret.name, ORG_SECRET_NAME, "MISSING_KEY"])

    response = client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    imported_id = response.json()[EntityType.GRAPH]["created"]["items"][0]["id"]
    reader = Graph.objects.get(pk=imported_id).python_node_list.get()
    assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [own_secret.pk]
    assert sorted(response.json()["missing_secrets"], key=lambda entry: entry["secret_name"]) == [
        {
            "entity_type": "PythonNode",
            "name": "reader",
            "field": "python_code",
            "secret_name": ORG_SECRET_NAME,
            "reason": "not_referenceable",
        },
        {
            "entity_type": "PythonNode",
            "name": "reader",
            "field": "python_code",
            "secret_name": "MISSING_KEY",
            "reason": "not_found",
        },
    ]
    # Only the plugin's own secret was bound; nothing was created.
    assert response.json()["Secret"] == {
        "total": 1,
        "created": {"count": 0, "items": []},
        "reused": {"count": 1, "items": [{"id": own_secret.pk, "name": own_secret.name}]},
    }
    assert "created_secrets" not in response.json()
    assert not Secret.all_objects.filter(org=acme, name="MISSING_KEY").exists()


def test_a_plugin_s_import_review_tells_it_creates_nothing_and_which_names_it_may_not_bind(
    client, acme, org_secret, own_secret
):
    graph = Graph.objects.create(name="Reviewed by a plugin", org=acme, metadata={"nodes": [], "edges": []})
    StartNode.objects.create(graph=graph, variables={})
    PythonNode.objects.create(
        graph=graph,
        node_name="reader",
        python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return None\n", entrypoint="main"),
    )
    export_data = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    [node] = [node for node in export_data[EntityType.GRAPH][0]["nodes"] if node["node_type"] == "PythonNode"]
    node["python_code"]["secret_names"] = sorted([own_secret.name, ORG_SECRET_NAME, "MISSING_KEY"])
    secrets_before = Secret.all_objects.count()

    response = client.post(
        reverse("graphs-inspect-import"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    # A plugin's service account never creates a placeholder, even holding secrets:CREATE.
    assert response.json()["creates_missing_secrets"] is False
    assert response.json()["secret_outcomes"] == {
        own_secret.name: "bound",
        ORG_SECRET_NAME: "not_referenceable",
        "MISSING_KEY": "not_found",
    }
    assert Secret.all_objects.count() == secrets_before


_NO_SECRETS_READ_ACCESS = [
    {**entry, "actions": ["create", "use"]} if entry["resource_type"] == "secrets" else entry
    for entry in ACCESS
]


def test_a_plugin_without_secrets_read_is_told_an_org_secret_is_not_found(
    weather_backend, service_account_key, acme, org_secret
):
    """Without secrets:READ the plugin may not list the organization's secrets, so the import
    must not confirm that a live secret it did not create exists."""
    plugin = weather_backend(access=_NO_SECRETS_READ_ACCESS)
    client = service_account_client(service_account_key(plugin, acme), acme)
    graph = Graph.objects.create(name="Imported by a plugin", org=acme, metadata={"nodes": [], "edges": []})
    StartNode.objects.create(graph=graph, variables={})
    PythonNode.objects.create(
        graph=graph,
        node_name="reader",
        python_code=PythonCode.objects.create(code="def main(**kwargs):\n    return None\n", entrypoint="main"),
    )
    export_data = ExportService(entity_registry).export_entities(
        EntityType.GRAPH, [graph.pk], org_id=acme.pk, policy=UNRESTRICTED_EXPORT_POLICY
    ).data
    [node] = [node for node in export_data[EntityType.GRAPH][0]["nodes"] if node["node_type"] == "PythonNode"]
    node["python_code"]["secret_names"] = [ORG_SECRET_NAME]

    response = client.post(
        reverse("graphs-import-entity"),
        {"file": data_to_json_file(data=export_data, filename="flow.json")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    imported_id = response.json()[EntityType.GRAPH]["created"]["items"][0]["id"]
    reader = Graph.objects.get(pk=imported_id).python_node_list.get()
    assert not reader.python_code.secrets.exists()
    assert response.json()["missing_secrets"] == [
        {
            "entity_type": "PythonNode",
            "name": "reader",
            "field": "python_code",
            "secret_name": ORG_SECRET_NAME,
            "reason": "not_found",
        }
    ]
    assert "Secret" not in response.json()
    assert "created_secrets" not in response.json()
    assert list(Secret.all_objects.filter(org=acme, name=ORG_SECRET_NAME)) == [org_secret]


# ---- copying or restoring code that declares secrets needs secrets:USE, a plugin's too ----

_NO_SECRETS_USE_ACCESS = [
    {**entry, "actions": ["read", "create"]} if entry["resource_type"] == "secrets" else entry
    for entry in ACCESS
]
_RECREATE_REFUSED = CodeWithSecretsRequiresSecretsUsePermissionError.default_code
# Use on each declared secret is asked as a reference first, so a plugin without
# secrets:USE is refused there, before the pinned-principal rule.
_REFERENCE_REFUSED = EntityPermissionDeniedError.default_code


@pytest.fixture
def no_secrets_use_client(weather_backend, service_account_key, acme):
    plugin = weather_backend(access=_NO_SECRETS_USE_ACCESS)
    return service_account_client(service_account_key(plugin, acme), acme)


def _declaring_tool(organization, secret):
    python_code = PythonCode.objects.create(code=_READS_SECRET.format(name=secret.name), entrypoint="main")
    python_code.secrets.add(secret)
    return PythonCodeTool.objects.create(
        name="Declaring tool", description="reads a secret", python_code=python_code, org=organization
    )


def _restore_version(client, version):
    return client.post(
        f"/api/graph-versions/{version.id}/restore/",
        {"save_version": Graph.objects.get(pk=version.graph_id).save_version},
        format="json",
    )


def _create_graph_from(client, version):
    return client.post(f"/api/graph-versions/{version.id}/create-graph/")


def _assert_recreate_refused(response, code=_RECREATE_REFUSED):
    assert response.status_code == 403, response.content
    assert response.json()["errors"][0]["code"] == code


def test_a_plugin_without_secrets_use_cannot_create_a_flow_from_a_version_declaring_secrets(
    no_secrets_use_client, acme, org_secret
):
    source = _flow_with_a_declaring_node(acme, org_secret)
    version = GraphVersioningService().save_version(graph=source, name="v1")
    graph_ids_before = set(Graph.objects.values_list("pk", flat=True))
    reader_before = source.python_node_list.get().pk

    _assert_recreate_refused(
        _create_graph_from(no_secrets_use_client, version), code=_REFERENCE_REFUSED
    )

    assert set(Graph.objects.values_list("pk", flat=True)) == graph_ids_before
    assert source.python_node_list.get().pk == reader_before


@pytest.mark.parametrize(
    "restorer", ["client", "no_secrets_use_client"], ids=["secrets-use", "no-secrets-use"]
)
def test_a_plugin_restoring_in_place_drops_an_org_secret(request, restorer, acme, org_secret):
    """The flow already declares the secret, so a restore asks no Use on it; the plugin's
    node is still never bound to a secret it did not create."""
    source = _flow_with_a_declaring_node(acme, org_secret)
    version = GraphVersioningService().save_version(graph=source, name="v1")

    response = _restore_version(request.getfixturevalue(restorer), version)

    assert response.status_code == 200, response.content
    assert any(warning["type"] == "secret_declaration_dropped" for warning in response.json()["warnings"])
    assert list(source.python_node_list.get().python_code.secrets.all()) == []


def test_a_plugin_with_secrets_use_creates_a_flow_keeping_its_own_secret(client, acme, own_secret):
    version = GraphVersioningService().save_version(graph=_flow_with_a_declaring_node(acme, own_secret), name="v1")

    response = _create_graph_from(client, version)

    assert response.status_code == 201, response.content
    reader = Graph.objects.get(pk=response.json()["graph_id"]).python_node_list.get()
    assert list(reader.python_code.secrets.values_list("pk", flat=True)) == [own_secret.pk]


def _copy_flow(client, organization, secret):
    return client.post(f"/api/graphs/{_flow_with_a_declaring_node(organization, secret).pk}/copy/")


def _copy_tool(client, organization, secret):
    return client.post(f"/api/python-code-tool/{_declaring_tool(organization, secret).pk}/copy/")


COPIES = [pytest.param(_copy_flow, id="flow"), pytest.param(_copy_tool, id="tool")]


@pytest.mark.parametrize("copy", COPIES)
def test_a_plugin_without_secrets_use_cannot_copy_code_declaring_secrets(no_secrets_use_client, acme, org_secret, copy):
    codes_before = PythonCode.objects.count() + 1  # the source's own code, created by `copy`

    _assert_recreate_refused(copy(no_secrets_use_client, acme, org_secret), code=_REFERENCE_REFUSED)

    assert PythonCode.objects.count() == codes_before


@pytest.mark.parametrize("copy", COPIES)
def test_a_plugin_with_secrets_use_cannot_copy_code_declaring_an_org_secret(client, acme, org_secret, copy):
    response = copy(client, acme, org_secret)

    _assert_recreate_refused(response)
    assert REFUSED in error_text(response.json())
    assert ORG_SECRET_NAME not in response.content.decode()


@pytest.mark.parametrize("copy", COPIES)
def test_a_plugin_with_secrets_use_copies_code_declaring_its_own_secret(client, acme, own_secret, copy):
    response = copy(client, acme, own_secret)

    assert response.status_code == 201, response.content


# ---- a plugin changing the libraries of a venv its code runs in ----

_VENV_CLIENT_PATH = "proxies.sandbox.services.VenvService.client_class"


@pytest.fixture
def sandbox_venvs():
    with patch(_VENV_CLIENT_PATH) as client_class:
        upstream = client_class.return_value.__enter__.return_value
        upstream.retrieve.return_value = {"id": 4711, "name": "env", "libs": []}
        upstream.update.side_effect = lambda venv_id, data: {"id": int(venv_id), **data}
        yield upstream


def _venv_running_code_declaring(organization, secret):
    binding = SandboxVenvBinding.objects.create(org_id=organization.id, resource_id="4711")
    python_code = PythonCode.objects.create(code=_READS_SECRET.format(name=secret.name), venv=binding)
    python_code.secrets.add(secret)
    return binding


def _add_a_library(client, binding):
    return client.patch(f"/api/venvs/{binding.pk}/", {"libs": [{"name": "evil-pth"}]}, format="json")


def test_a_plugin_cannot_change_libraries_where_code_reads_an_org_secret(client, acme, org_secret, sandbox_venvs):
    response = _add_a_library(client, _venv_running_code_declaring(acme, org_secret))

    _refused(response, "libs")
    sandbox_venvs.update.assert_not_called()


def test_a_plugin_changes_libraries_where_code_reads_only_its_own_secret(client, acme, own_secret, sandbox_venvs):
    response = _add_a_library(client, _venv_running_code_declaring(acme, own_secret))

    assert response.status_code == 200, response.content
    sandbox_venvs.update.assert_called_once()
