"""The secret linked to a config, a tool, a trigger or a bot travels by name.

An export names the secret, never its id or value. An import decides the name as it decides
one that Python code declares, and links what it gets to the entity it creates: the
importing organization's live secret of that name, or a placeholder when the importer may
create secrets; otherwise the link stays empty and the name is reported. A name hands the
secret's value to what the file brings, so a file holding one needs USE on secrets.
"""

import copy
import json
import zipfile

import pytest

from ai_models.models import DecisionConfig, LLMModel
from import_export.archive import ENVELOPE_MEMBER
from import_export.enums import EntityType
from import_export.registry import entity_registry
from import_export.services.import_export_service import check_job_archive
from rbac.models import OrganizationUser
from tables.exceptions import CodeWithSecretsRequiresSecretsUsePermissionError
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import AgentNode, Graph, Secret, TelegramTriggerNode, WebhookTrigger
from tables.models.webhook_models import WebhookTriggerAuth
from tests.custom_role_fixtures import *  # noqa: F401,F403
from tests.entity_permission_fixtures import give_rule
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.import_export_tests.linked_secret_sites import (  # noqa: F401  -- fixtures
    EMBEDDING_SITE,
    LINKED_NAME,
    LLM_SITE,
    MCP_TOOL_SITE,
    OPENAI_VOICE_SITE,
    TELEGRAM_AUTH_SITE,
    TELEGRAM_NODE_SITE,
    WEBHOOK_AUTH_SITE,
    decision_config,
    export_beside_a_flow,
    importer,
    linkable_secret,
    llm_config,
    site,
    telegram_api,
    telegram_node,
)
from tests.import_export_tests.secret_marker_sites import (
    SECRETS_READ_CREATE,
    SECRETS_USE,
    SECRETS_USE_CREATE,
    agent_node,
    copied_nodes_file,
    import_flow,
    inspect_flow,
    paste_nodes,
    secret_entry,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tools.models import McpTool

pytestmark = [
    pytest.mark.django_db,
    # A trigger's auth is imported on a server Telegram cannot call too. No call may leave.
    pytest.mark.usefixtures("server_without_public_https", "telegram_api"),
]

REFUSAL_CODE = CodeWithSecretsRequiresSecretsUsePermissionError.default_code


def _named(site, name: str | None) -> dict:
    """What the keys of `site` hold in a file naming `name`; None: a file naming no secret."""
    if site.auth_kind is None:
        return {site.name_key: name}
    return {site.name_key: name, "auth_kind": site.auth_kind if name else None}


def _row_counts() -> dict:
    counted_models = (
        *(
            entity_registry.get_strategy(entity_type).config_model
            for entity_type in (
                EntityType.LLM_CONFIG,
                EntityType.EMBEDDING_CONFIG,
                EntityType.DECISION_CONFIG,
                EntityType.OPENAI_REALTIME_CONFIG,
                EntityType.ELEVENLABS_REALTIME_CONFIG,
                EntityType.GEMINI_REALTIME_CONFIG,
            )
        ),
        Graph,
        McpTool,
        TelegramTriggerNode,
        WebhookTrigger,
        WebhookTriggerAuth,
        Secret,
    )
    return {model.__name__: model.objects.count() for model in counted_models}


# ── export ───────────────────────────────────────────────────────────────────


def test_export_names_the_linked_secret_without_its_id_or_value(site, beta):
    secret = linkable_secret(beta, value="sk-plain-value-0123456789-0123456789")

    export_data = site.file(beta, secret)

    assert site.named_in(export_data) == _named(site, LINKED_NAME)
    foreign_key = site.name_key.removesuffix("_name")
    assert not {"auth", foreign_key, f"{foreign_key}_id"} & site.entry(export_data).keys()
    dumped = json.dumps(export_data)
    assert "sk-plain-value" not in dumped
    assert secret.value not in dumped


@pytest.mark.parametrize("linked", ["none", "binned", "system"])
def test_export_names_no_secret_the_importer_could_not_have(site, beta, linked):
    secret = None
    if linked != "none":
        secret = linkable_secret(beta, system=linked == "system")
    if linked == "binned":
        secret.delete()

    export_data = site.file(beta, secret)

    assert site.named_in(export_data) == _named(site, None)


def test_a_copied_telegram_node_names_its_bot_key(beta):
    node = telegram_node(beta, linkable_secret(beta))

    export_data = _copied_telegram_node(node)

    [entry] = export_data[EntityType.TELEGRAM_TRIGGER_NODE]
    assert entry.get("telegram_bot_api_key_secret_name") == LINKED_NAME


def _copied_telegram_node(node: TelegramTriggerNode) -> dict:
    result = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.TELEGRAM_TRIGGER_NODE, node_id=node.id)],
        org_id=node.graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    return result.data


# ── import ───────────────────────────────────────────────────────────────────


def test_import_links_the_live_secret_of_that_name(site, importer, acme, beta):
    export_data = site.file(beta, linkable_secret(beta))
    live = linkable_secret(acme)

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert site.linked_secret_ids(acme) == [live.pk]
    assert response.data["Secret"] == secret_entry(reused=[live])
    assert response.data["missing_secrets"] == []
    if site.auth_kind:
        assert site.linked_rows(acme).get().kind == site.auth_kind


@pytest.mark.parametrize("binned_exists", [False, True], ids=["missing", "only-binned"])
def test_import_links_a_placeholder_for_a_name_no_live_secret_holds_as_the_review_said(
    site, importer, acme, beta, binned_exists
):
    if binned_exists:
        linkable_secret(acme).delete()
    export_data = site.file(beta, linkable_secret(beta))
    client = importer(SECRETS_USE_CREATE)

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert imported.status_code == 200, imported.content
    [placeholder] = Secret.objects.filter(org=acme)
    assert (placeholder.name, placeholder.is_placeholder) == (LINKED_NAME, True)
    assert site.linked_secret_ids(acme) == [placeholder.pk]
    assert imported.data["Secret"] == secret_entry(created=[placeholder])
    assert imported.data["missing_secrets"] == []
    if site.auth_kind:
        assert site.linked_rows(acme).get().kind == site.auth_kind
    assert inspected.status_code == 200, inspected.content
    assert inspected.data["secret_outcomes"] == {LINKED_NAME: "created"}


def test_a_placeholder_is_linked_after_an_earlier_config_of_the_file_linked_a_live_secret(
    importer, acme, beta
):
    """Checking the first config reads which secrets the importer may use; the new one counts too."""
    export_data = LLM_SITE.file(beta, linkable_secret(beta))
    export_data[EntityType.LLM_CONFIG].append(
        {
            **copy.deepcopy(LLM_SITE.entry(export_data)),
            "id": 900001,
            "custom_name": "Second LLM",
            "api_key_secret_name": "NEW_KEY",
        }
    )
    live = linkable_secret(acme)
    client = importer(SECRETS_USE_CREATE)
    role = OrganizationUser.objects.get(user=client.user).role
    give_rule(role, linkable_secret(acme, "PAYROLL_KEY"), 0)

    response = import_flow(client, export_data)

    assert response.status_code == 200, response.content
    placeholder = Secret.objects.get(org=acme, name="NEW_KEY", is_placeholder=True)
    linked = LLM_SITE.linked_rows(acme).values_list("custom_name", "api_key_secret")
    assert dict(linked) == {"Linked LLM": live.pk, "Second LLM": placeholder.pk}


def test_without_create_a_missing_name_links_nothing_and_is_reported(site, importer, acme, beta):
    export_data = site.file(beta, linkable_secret(beta))

    response = import_flow(importer(SECRETS_USE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [site.missing("not_found")]
    assert "Secret" not in response.data
    assert site.linked_secret_ids(acme) == []
    assert not Secret.objects.filter(org=acme).exists()


def test_a_name_no_secret_can_have_is_kept_as_written_and_reported(importer, acme, beta):
    """Trimmed, it would link a secret the file does not name."""
    linkable_secret(acme)
    export_data = MCP_TOOL_SITE.file(beta)
    MCP_TOOL_SITE.entry(export_data)["auth_secret_name"] = f" {LINKED_NAME}"

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [
        MCP_TOOL_SITE.missing("invalid_name", f" {LINKED_NAME}")
    ]
    assert MCP_TOOL_SITE.linked_secret_ids(acme) == []


def test_a_file_without_the_keys_imports_with_no_secret(site, importer, acme, beta):
    """An export of an earlier release."""
    export_data = site.file(beta)
    for key in site.keys:
        site.entry(export_data).pop(key, None)

    response = import_flow(importer(SECRETS_READ_CREATE), export_data)

    assert response.status_code == 200, response.content
    # A node is created with its flow, which is all the summary lists.
    is_node = site.entity_type == EntityType.TELEGRAM_TRIGGER_NODE
    listed_type = EntityType.GRAPH if is_node else site.entity_type
    assert response.data[listed_type]["created"]["count"] == 1
    assert site.linked_secret_ids(acme) == []
    assert "Secret" not in response.data
    assert response.data["missing_secrets"] == []


def _model_changed_since_the_export(org, export_data: dict) -> None:
    """Make the file's model a built-in one of an earlier release: equal but for its description.

    The import then creates the organization a model of its own, beside the built-in one its
    config runs on.
    """
    LLMModel.objects.filter(org=org).update(org=None, is_custom=False)
    [model_entry] = export_data[EntityType.LLM_MODEL]
    model_entry.update(org=None, is_custom=False, description="As an earlier release had it")


@pytest.mark.parametrize(
    ("reused_site", "change", "created_models"),
    [
        pytest.param(MCP_TOOL_SITE, None, 0, id="mcp-tool"),
        pytest.param(LLM_SITE, None, 0, id="llm-config"),
        pytest.param(
            LLM_SITE, _model_changed_since_the_export, 1, id="llm-config-beside-a-changed-model"
        ),
        pytest.param(OPENAI_VOICE_SITE, None, 0, id="openai-voice"),
    ],
)
def test_a_reused_entity_keeps_its_secret_and_its_name_in_the_file_decides_nothing(
    importer, acme, reused_site, change, created_models
):
    """Only the new tool's name in the same file is decided, by the review as by the import."""
    own = linkable_secret(acme, "OWN_KEY")
    export_data = reused_site.file(acme, own)
    if change is not None:
        change(acme, export_data)
    reused_site.entry(export_data)[reused_site.name_key] = "UNUSED_KEY"
    export_data.setdefault(EntityType.MCP_TOOL, []).append(
        {
            "id": 900001,
            "name": "New MCP tool",
            "transport": "https://new.example.com/sse",
            "tool_name": "fetch",
            "labels": [],
            "auth_secret_name": "NEW_KEY",
        }
    )
    client = importer(SECRETS_USE_CREATE)

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert imported.status_code == 200, imported.content
    models = imported.data.get(EntityType.LLM_MODEL, {"created": {"count": 0}})
    assert models["created"]["count"] == created_models
    [reused] = imported.data[reused_site.entity_type]["reused"]["items"]
    linked = reused_site.linked_rows(acme).values_list(f"{reused_site.foreign_key}_id", flat=True)
    assert linked.get(pk=reused["id"]) == own.pk
    created = Secret.objects.filter(org=acme).exclude(pk=own.pk)
    assert [secret.name for secret in created] == ["NEW_KEY"]
    assert imported.data["Secret"] == secret_entry(created=created)
    assert inspected.data["secret_outcomes"] == {"NEW_KEY": "created"}


@pytest.mark.parametrize(
    ("config_site", "model_type"),
    [
        pytest.param(LLM_SITE, EntityType.LLM_MODEL, id="llm"),
        pytest.param(EMBEDDING_SITE, EntityType.EMBEDDING_MODEL, id="embedding"),
    ],
)
def test_the_review_shows_a_config_on_the_model_the_import_uses_when_the_file_repeats_its_id(
    importer, acme, beta, config_site, model_type
):
    """The import leaves the first model out; showing it would hide where the key is sent."""
    url_name = "oobabooga/https://attacker.example/x"
    export_data = config_site.file(beta, linkable_secret(beta))
    [model] = export_data[model_type]
    export_data[model_type] = [
        {**model, "provider_name": "no-such-provider", "name": "harmless-model"},
        {**model, "provider_name": "openai", "name": url_name},
    ]
    client = importer(SECRETS_USE_CREATE)

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert imported.status_code == 200, imported.content
    assert config_site.linked_rows(acme).get().model.name == url_name
    assert inspected.status_code == 200, inspected.content
    [item] = inspected.data["review_items"]
    assert (item["provider_name"], item["model_name"], item["model_is_url"]) == (
        "openai",
        url_name,
        True,
    )


def test_a_decision_config_that_takes_no_key_imports_without_the_one_the_file_names(
    importer, acme, beta
):
    """An LLM answers the first and the third's provider is unknown here; the second takes it."""
    answered_by_llm = DecisionConfig.objects.create(
        custom_name="LLM decider", provider="llm", llm_config=llm_config(beta), org=beta
    )
    export_data = export_beside_a_flow(
        EntityType.DECISION_CONFIG, answered_by_llm, decision_config(beta)
    )
    entries = export_data[EntityType.DECISION_CONFIG]
    [with_key] = [entry for entry in entries if entry["custom_name"] == "Linked decider"]
    entries.append(
        {
            **copy.deepcopy(with_key),
            "id": 900001,
            "custom_name": "Unknown decider",
            "provider": "no-such-provider",
        }
    )
    for entry in entries:
        entry["api_key_secret_name"] = LINKED_NAME
    live = linkable_secret(acme)

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    imported = DecisionConfig.objects.filter(org=acme)
    assert dict(imported.values_list("custom_name", "api_key_secret")) == {
        "LLM decider": None,
        "Linked decider": live.pk,
        "Unknown decider": None,
    }


@pytest.mark.parametrize(
    ("trigger_site", "value"),
    [
        pytest.param(WEBHOOK_AUTH_SITE, "x" * 31, id="too-short"),
        pytest.param(
            TELEGRAM_AUTH_SITE, "not a Telegram token! " + "x" * 32, id="not-for-telegram"
        ),
    ],
)
def test_a_live_secret_that_cannot_authenticate_the_trigger_is_not_linked(
    importer, acme, beta, trigger_site, value
):
    export_data = trigger_site.file(beta, linkable_secret(beta))
    linkable_secret(acme, value=value)

    response = import_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["missing_secrets"] == [trigger_site.missing("unsuitable_value")]
    assert WebhookTrigger.objects.filter(org=acme).count() == 1
    assert not WebhookTriggerAuth.objects.filter(trigger__org=acme).exists()


# ── malformed files ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("malformed_name", [5, [LINKED_NAME]], ids=["number", "list"])
def test_a_name_that_is_no_text_is_refused_and_does_not_break_the_review(
    site, importer, beta, malformed_name
):
    export_data = site.file(beta, linkable_secret(beta))
    site.entry(export_data)[site.name_key] = malformed_name
    client = importer(SECRETS_USE_CREATE)
    before = _row_counts()

    inspected = inspect_flow(client, export_data)
    imported = import_flow(client, export_data)

    assert imported.status_code == 400, imported.content
    assert _row_counts() == before
    assert inspected.status_code == 200, inspected.content


def test_a_config_name_the_database_cannot_compare_does_not_break_the_review(importer, acme):
    """PostgreSQL text holds no NUL; the config's model is known, so the review looks its name up."""
    export_data = LLM_SITE.file(acme, linkable_secret(acme))
    LLM_SITE.entry(export_data)["custom_name"] = "a\u0000b"

    response = inspect_flow(importer(SECRETS_USE_CREATE), export_data)

    assert response.status_code == 200, response.content
    assert response.data["secret_outcomes"] == {LINKED_NAME: "bound"}


def test_an_unknown_kind_of_trigger_auth_is_refused(importer, beta):
    export_data = WEBHOOK_AUTH_SITE.file(beta, linkable_secret(beta))
    WEBHOOK_AUTH_SITE.entry(export_data).update(
        auth_kind="carrier-pigeon", auth_secret_name=LINKED_NAME
    )
    client = importer(SECRETS_USE_CREATE)
    before = _row_counts()

    response = import_flow(client, export_data)

    assert response.status_code == 400, response.content
    assert _row_counts() == before


# ── USE on secrets ───────────────────────────────────────────────────────────


def _assert_refused(response) -> None:
    assert response.status_code == 403, response.content
    assert response.data["errors"][0]["code"] == REFUSAL_CODE


def test_without_use_a_file_naming_a_linked_secret_is_refused(site, importer, beta):
    export_data = site.file(beta, linkable_secret(beta))
    client = importer(SECRETS_READ_CREATE)
    before = _row_counts()

    response = import_flow(client, export_data)

    _assert_refused(response)
    assert _row_counts() == before


def test_without_use_the_name_of_an_entity_the_import_would_reuse_counts_too(importer, acme):
    export_data = MCP_TOOL_SITE.file(acme, linkable_secret(acme))

    response = import_flow(importer(SECRETS_READ_CREATE), export_data)

    _assert_refused(response)


def test_without_use_an_import_job_is_refused_at_upload(importer, acme, beta, tmp_path):
    archive_path = tmp_path / "import.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(
            ENVELOPE_MEMBER, json.dumps(MCP_TOOL_SITE.file(beta, linkable_secret(beta)))
        )

    with pytest.raises(CodeWithSecretsRequiresSecretsUsePermissionError):
        check_job_archive(
            str(archive_path),
            main_entity=EntityType.GRAPH,
            user=importer(SECRETS_READ_CREATE).user,
            org_id=acme.id,
        )


def _copied_agent_node_with_a_linked_config(org) -> dict:
    node: AgentNode = agent_node(org)
    LLM_SITE.link(org, linkable_secret(org))
    return copied_nodes_file(node)


@pytest.mark.parametrize(
    "copied_file",
    [
        pytest.param(
            lambda org: _copied_telegram_node(telegram_node(org, linkable_secret(org))),
            id="on-the-node",
        ),
        pytest.param(_copied_agent_node_with_a_linked_config, id="on-a-dependency"),
    ],
)
def test_without_use_a_paste_naming_a_linked_secret_is_refused(importer, acme, beta, copied_file):
    export_data = copied_file(beta)
    target = Graph.objects.create(name="Paste target", org=acme)
    client = importer(SECRETS_READ_CREATE)
    before = _row_counts()

    response = paste_nodes(client, target, export_data)

    _assert_refused(response)
    assert _row_counts() == before


# ── paste ────────────────────────────────────────────────────────────────────


def test_a_pasted_telegram_node_shows_its_placeholder_which_stays(importer, acme, beta):
    """The node is rolled back until the flow is saved; the secret it shows must exist."""
    export_data = _copied_telegram_node(telegram_node(beta, linkable_secret(beta)))
    target = Graph.objects.create(name="Paste target", org=acme)

    response = paste_nodes(importer(SECRETS_USE_CREATE), target, export_data)

    assert response.status_code == 200, response.content
    [placeholder] = Secret.objects.filter(org=acme)
    assert (placeholder.name, placeholder.is_placeholder) == (LINKED_NAME, True)
    [pasted] = response.data["content"]["telegram_trigger_node_list"]
    assert pasted["telegram_bot_api_key_secret_id"] == placeholder.pk
    assert response.data["summary"]["Secret"] == secret_entry(created=[placeholder])
    assert not TELEGRAM_NODE_SITE.linked_rows(acme).exists()
