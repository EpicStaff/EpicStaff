"""Per-item permissions on secrets, and Use on each secret a write starts to reference.

The custom role "Support" may View secrets by default. The secret "Stripe key" has no own
rule, so it is view-only; an own rule gives the role View, Use and Delete on the secret
"OpenAI key"; an own rule with no actions hides the secret "Payroll key".
"""

import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ai_models.models import LLMConfig, LLMModel, Provider
from rbac.models import OrganizationUser, RoleFlowEntityPermission, RolePermission
from rbac.models.enums import Permission, ResourceType
from realtime.models import OpenAIRealtimeConfig
from tables.models import Graph, Secret
from tools.models import McpTool, PythonCodeTool
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    PythonNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.python_models import PythonCode
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.services.secrets import secret_service
from tables.services.telegram_trigger_service import TelegramTriggerService
from tests.entity_permission_fixtures import (
    ITEM_FACTORIES,
    client_of,
    denied,
    give_rule,
    make_role,
    rows_of,
    without_digits,
)
from tests.error_envelope import error_codes, error_context, error_text
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE, USE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.USE,
)
SECRETS_URL = "/api/secrets/"
LLM_CONFIGS_URL = "/api/llm-configs/"
MCP_TOOLS_URL = "/api/mcp-tools/"
PYTHON_TOOLS_URL = "/api/python-code-tool/"
SECRET_NAMES = {"Stripe key", "OpenAI key", "Payroll key"}
MISSING_ID = 999_999
PLAIN_CODE = "def main(**kwargs):\n    return 1\n"
OTHER_CODE = PLAIN_CODE.replace("1", "2")
LEAKING_CODE = 'def main(**kwargs):\n    return get_secret("Stripe key")\n'


@pytest.fixture
def support_role(acme):
    return make_role(
        acme,
        "Support",
        **{
            ResourceType.SECRETS.value: int(READ | CREATE),
            ResourceType.LLM_CONFIGS.value: int(READ | CREATE | UPDATE),
            ResourceType.TOOLS.value: int(READ | CREATE | UPDATE),
            ResourceType.WEBHOOKS.value: int(READ | UPDATE),
            ResourceType.FLOWS.value: int(READ),
        },
    )


@pytest.fixture
def support_client(django_user_model, acme, support_role):
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support_role)
    return client_of(user, acme)


@pytest.fixture
def secrets(acme, support_role):
    make = ITEM_FACTORIES["secret"]
    secrets = SimpleNamespace(
        view_only=make(acme, "Stripe key"),
        usable=make(acme, "OpenAI key"),
        hidden=make(acme, "Payroll key"),
    )
    give_rule(support_role, secrets.usable, READ | USE | DELETE)
    give_rule(support_role, secrets.hidden, 0)
    return secrets


def llm_config_payload(name, model, secret_id):
    return {"custom_name": name, "model": model.id, "api_key_secret_id": secret_id}


def python_tool_payload(name, secret_ids, code="def main(**kwargs):\n    return 1\n"):
    return {
        "name": name,
        "description": "Calls the billing provider",
        "variables": [],
        "python_code": {
            "code": code,
            "entrypoint": "main",
            "libraries": [],
            "global_kwargs": {},
            "secret_ids": secret_ids,
        },
    }


# ---- the secret itself ----


@pytest.mark.django_db
def test_view_only_secret_is_listed_but_cannot_be_newly_referenced(support_client, acme, secrets):
    listed = support_client.get(SECRETS_URL)
    tool = McpTool.objects.create(
        name="Billing", org=acme, transport="https://example.com/mcp", tool_name="charge"
    )

    referenced = support_client.patch(
        f"{MCP_TOOLS_URL}{tool.id}/", {"auth_secret_id": secrets.view_only.id}, format="json"
    )

    assert listed.status_code == 200, listed.content
    assert {
        row["name"]: row["entity_actions_allowed"]
        for row in rows_of(listed)
        if row["name"] in SECRET_NAMES
    } == {"Stripe key": ["read"], "OpenAI key": ["read", "delete", "use"]}
    assert referenced.status_code == 403, referenced.content
    assert error_context(referenced.json())["denied_entities"] == denied(secrets.view_only, "use")
    tool.refresh_from_db()
    assert tool.auth_secret_id is None


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "path"), [("get", ""), ("delete", ""), ("get", "usage/")])
def test_secret_hidden_item_is_404(support_client, secrets, method, path):
    send = getattr(support_client, method)

    hidden = send(f"{SECRETS_URL}{secrets.hidden.id}/{path}")
    missing = send(f"{SECRETS_URL}{MISSING_ID}/{path}")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert Secret.objects.filter(pk=secrets.hidden.pk).exists()


@pytest.mark.django_db
def test_delete_needs_delete_on_that_secret(support_client, secrets):
    view_only = support_client.delete(f"{SECRETS_URL}{secrets.view_only.id}/")
    with_delete = support_client.delete(f"{SECRETS_URL}{secrets.usable.id}/")

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "delete")
    assert Secret.objects.filter(pk=secrets.view_only.pk).exists()
    assert with_delete.status_code == 204, with_delete.content
    assert not Secret.objects.filter(pk=secrets.usable.pk).exists()


@pytest.mark.django_db
def test_changing_a_value_needs_edit_on_that_secret(support_client, support_role, acme, secrets):
    editable = ITEM_FACTORIES["secret"](acme, "Refunds key")
    give_rule(support_role, editable, READ | UPDATE)
    old_values = (secrets.view_only.value, editable.value)

    def change_value(secret_id):
        return support_client.put(
            f"{SECRETS_URL}{secret_id}/value/", {"value": "sk-new-value"}, format="json"
        )

    view_only = change_value(secrets.view_only.id)
    hidden, missing = change_value(secrets.hidden.id), change_value(MISSING_ID)
    with_edit = change_value(editable.id)

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "update")
    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert with_edit.status_code == 200, with_edit.content
    secrets.view_only.refresh_from_db()
    editable.refresh_from_db()
    assert secrets.view_only.value == old_values[0]
    assert editable.value != old_values[1]


@pytest.mark.django_db
def test_system_secret_never_appears(admin_acme, acme, gpt_4o_llm):
    # The built-in Org Admin holds every action on every secret of the organization.
    admin_client = client_of(admin_acme, acme)
    system = secret_service.create(text="minio", org=acme, name="storage-admin", system=True)

    listed = admin_client.get(SECRETS_URL)
    retrieved = admin_client.get(f"{SECRETS_URL}{system.id}/")
    usage = admin_client.get(f"{SECRETS_URL}{system.id}/usage/")
    referenced = admin_client.post(
        LLM_CONFIGS_URL, llm_config_payload("Billing model", gpt_4o_llm, system.id), format="json"
    )
    missing = admin_client.post(
        LLM_CONFIGS_URL, llm_config_payload("Billing model", gpt_4o_llm, MISSING_ID), format="json"
    )

    assert system.id not in {row["id"] for row in rows_of(listed)}
    assert retrieved.status_code == 404, retrieved.content
    assert usage.status_code == 404, usage.content
    assert referenced.status_code == 400, referenced.content
    assert without_digits(referenced) == without_digits(missing)
    assert not LLMConfig.objects.filter(custom_name="Billing model").exists()


# ---- starting to reference a secret ----


@pytest.mark.django_db
def test_referencing_a_secret_needs_use_on_that_secret(support_client, secrets, gpt_4o_llm):
    view_only = support_client.post(
        LLM_CONFIGS_URL,
        llm_config_payload("Refunds model", gpt_4o_llm, secrets.view_only.id),
        format="json",
    )
    with_use = support_client.post(
        LLM_CONFIGS_URL,
        llm_config_payload("Orders model", gpt_4o_llm, secrets.usable.id),
        format="json",
    )

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert not LLMConfig.objects.filter(custom_name="Refunds model").exists()
    assert with_use.status_code == 201, with_use.content
    assert LLMConfig.objects.get(custom_name="Orders model").api_key_secret_id == secrets.usable.id


# ---- changing the value of a secret trigger nodes authenticate with ----


def _webhook_trigger_using(flow, secret, kind):
    trigger = WebhookTrigger.objects.create(path=f"hook-{flow.id}", org=flow.org)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=kind, secret=secret)
    return trigger


# How a trigger node of `flow` comes to authenticate with `secret`.
TRIGGER_SECRET_BINDINGS = {
    "webhook trigger auth": lambda flow, secret: WebhookTriggerNode.objects.create(
        node_name="On order",
        graph=flow,
        webhook_trigger=_webhook_trigger_using(flow, secret, WebhookTriggerAuthKind.WEBHOOK),
        python_code=PythonCode.objects.create(code=""),
    ),
    "telegram secret token": lambda flow, secret: TelegramTriggerNode.objects.create(
        node_name="On message",
        graph=flow,
        webhook_trigger=_webhook_trigger_using(flow, secret, WebhookTriggerAuthKind.TELEGRAM),
    ),
    "telegram bot key": lambda flow, secret: TelegramTriggerNode.objects.create(
        node_name="On message", graph=flow, telegram_bot_api_key_secret=secret
    ),
}


@pytest.mark.django_db
@pytest.mark.parametrize("binding", sorted(TRIGGER_SECRET_BINDINGS))
def test_changing_a_value_trigger_nodes_use_needs_run_on_every_flow_holding_one(
    support_client, support_role, acme, binding
):
    secret = ITEM_FACTORIES["secret"](acme, "Bot key")
    give_rule(support_role, secret, READ | UPDATE)
    runnable, not_runnable, hidden = (
        ITEM_FACTORIES["flow"](acme, name) for name in ("Orders bot", "Support bot", "Payroll bot")
    )
    give_rule(support_role, runnable, READ | USE)
    give_rule(support_role, hidden, 0)
    # Saving a Telegram trigger node registers its webhook with Telegram.
    with patch.object(TelegramTriggerService, "register_telegram_trigger"):
        for flow in (runnable, not_runnable, hidden):
            TRIGGER_SECRET_BINDINGS[binding](flow, secret)

    def change_value():
        return support_client.put(
            f"{SECRETS_URL}{secret.id}/value/", {"value": "sk-new-value-1111-2222-3333-4444-5555-6666"}, format="json"
        )

    refused = change_value()
    secret.refresh_from_db()
    value_after_refusal = secret.value
    RoleFlowEntityPermission.objects.filter(role=support_role).update(permissions=int(READ | USE))
    give_rule(support_role, not_runnable, READ | USE)
    with patch.object(TelegramTriggerService, "register_telegram_trigger"):
        allowed = change_value()

    assert refused.status_code == 403, refused.content
    assert error_codes(refused.json())[0] == "trigger_nodes_require_use_permission"
    assert error_context(refused.json())["denied_entities"] == denied(not_runnable, "use")
    assert error_context(refused.json())["has_hidden_denied_entities"] is True
    assert value_after_refusal == "ciphertext"
    assert allowed.status_code == 200, allowed.content
    secret.refresh_from_db()
    assert secret.value != "ciphertext"


@pytest.mark.django_db
def test_referencing_a_hidden_secret_is_400_not_found(support_client, secrets, gpt_4o_llm):
    hidden = support_client.post(
        LLM_CONFIGS_URL,
        llm_config_payload("Payroll model", gpt_4o_llm, secrets.hidden.id),
        format="json",
    )
    missing = support_client.post(
        LLM_CONFIGS_URL, llm_config_payload("Payroll model", gpt_4o_llm, MISSING_ID), format="json"
    )
    # A hidden secret is decided before a view-only one of the same save can answer.
    with_view_only = support_client.post(
        PYTHON_TOOLS_URL,
        python_tool_payload("Payroll export", [secrets.view_only.id, secrets.hidden.id]),
        format="json",
    )
    with_missing = support_client.post(
        PYTHON_TOOLS_URL,
        python_tool_payload("Payroll export", [secrets.view_only.id, MISSING_ID]),
        format="json",
    )

    assert hidden.status_code == 400, hidden.content
    assert "api_key_secret_id" in error_text(hidden.json())
    assert without_digits(hidden) == without_digits(missing)
    assert with_view_only.status_code == 400, with_view_only.content
    assert without_digits(with_view_only) == without_digits(with_missing)
    assert not LLMConfig.objects.filter(custom_name="Payroll model").exists()
    assert not PythonCodeTool.objects.filter(name="Payroll export").exists()


@pytest.mark.django_db
@pytest.mark.parametrize("kept", ["view_only", "hidden"])
def test_keeping_an_existing_reference_needs_nothing(support_client, acme, secrets, gpt_4o_llm, kept):
    secret = getattr(secrets, kept)
    config = LLMConfig.objects.create(
        custom_name="Refunds model", model=gpt_4o_llm, api_key_secret=secret, org=acme
    )
    realtime = OpenAIRealtimeConfig.objects.create(
        custom_name="Refunds voice", api_key_secret=secret, org=acme
    )

    resent = support_client.patch(
        f"{LLM_CONFIGS_URL}{config.id}/",
        {"custom_name": "Refunds", "api_key_secret_id": secret.id},
        format="json",
    )
    # Moved from one field of the same config to another: still the same reference.
    moved = support_client.patch(
        f"/api/openai-realtime-configs/{realtime.id}/",
        {"api_key_secret_id": None, "transcription_api_key_secret_id": secret.id},
        format="json",
    )
    removed = support_client.patch(
        f"{LLM_CONFIGS_URL}{config.id}/", {"api_key_secret_id": None}, format="json"
    )
    added_again = support_client.patch(
        f"{LLM_CONFIGS_URL}{config.id}/", {"api_key_secret_id": secret.id}, format="json"
    )

    assert resent.status_code == 200, resent.content
    assert moved.status_code == 200, moved.content
    realtime.refresh_from_db()
    assert realtime.transcription_api_key_secret_id == secret.id
    assert removed.status_code == 200, removed.content
    config.refresh_from_db()
    if kept == "view_only":
        # Once removed, the reference is a new one again.
        assert added_again.status_code == 403, added_again.content
        assert (config.custom_name, config.api_key_secret_id) == ("Refunds", None)
    else:
        # The read shows a hidden secret as null: null keeps it, so the echo removes nothing.
        assert added_again.status_code == 200, added_again.content
        assert (config.custom_name, config.api_key_secret_id) == ("Refunds", secret.id)


@pytest.mark.django_db
def test_secret_named_in_python_code_markers_needs_use_on_it(support_client, acme, secrets):
    reads_stripe = 'def main(**kwargs):\n    return get_secret("Stripe key")\n'
    reads_openai = 'def main(**kwargs):\n    return get_secret("OpenAI key")\n'
    code = PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n", entrypoint="main")
    code.secrets.set([secrets.view_only])
    declaring = PythonCodeTool.objects.create(
        name="Refund helper", description="", python_code=code, org=acme
    )

    view_only = support_client.post(
        PYTHON_TOOLS_URL,
        python_tool_payload("Charge card", [secrets.view_only.id], reads_stripe),
        format="json",
    )
    with_use = support_client.post(
        PYTHON_TOOLS_URL,
        python_tool_payload("Ask model", [secrets.usable.id], reads_openai),
        format="json",
    )
    # Code that already declares a secret hands it to whatever the code becomes.
    rewritten = support_client.patch(
        f"{PYTHON_TOOLS_URL}{declaring.id}/",
        {"python_code": {"code": reads_stripe, "entrypoint": "main"}},
        format="json",
    )
    renamed = support_client.patch(
        f"{PYTHON_TOOLS_URL}{declaring.id}/", {"name": "Refunds"}, format="json"
    )

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert not PythonCodeTool.objects.filter(name="Charge card").exists()
    assert with_use.status_code == 201, with_use.content
    assert rewritten.status_code == 403, rewritten.content
    assert error_context(rewritten.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert renamed.status_code == 200, renamed.content
    code.refresh_from_db()
    assert "get_secret" not in code.code


@pytest.mark.django_db
def test_header_marker_needs_use_on_the_secret_it_names_and_hidden_equals_absent(
    support_client, secrets, gpt_4o_llm
):
    def create(name, secret_name):
        headers = {"Authorization": f"Bearer epicstaff_secret({secret_name})"}
        return support_client.post(
            LLM_CONFIGS_URL,
            {"custom_name": name, "model": gpt_4o_llm.id, "extra_headers": headers},
            format="json",
        )

    view_only = create("Refunds model", "Stripe key")
    with_use = create("Orders model", "OpenAI key")
    hidden = create("Payroll model", "Payroll key")
    absent = create("Payroll model", "Nobody's key")

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert with_use.status_code == 201, with_use.content
    assert hidden.status_code == 400, hidden.content
    assert "extra_headers" in error_text(hidden.json())
    assert hidden.json() == absent.json()
    assert set(LLMConfig.objects.values_list("custom_name", flat=True)) == {"Orders model"}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("carried", "status"), [("usable", 200), ("view_only", 403), ("hidden", 400)]
)
def test_changing_the_destination_needs_use_on_the_secret_it_carries(
    support_client, acme, secrets, carried, status
):
    secret = getattr(secrets, carried)
    tool = McpTool.objects.create(
        name="Billing",
        org=acme,
        transport="https://example.com/mcp",
        tool_name="charge",
        auth_secret=secret,
    )

    moved = support_client.patch(
        f"{MCP_TOOLS_URL}{tool.id}/", {"transport": "https://elsewhere.example/mcp"}, format="json"
    )

    assert moved.status_code == status, moved.content
    if status == 403:
        assert error_context(moved.json())["denied_entities"] == denied(secret, "use")
    if status == 400:
        # Names no secret: the caller may not see which one the tool carries.
        assert "transport" in error_text(moved.json())
        assert "Payroll" not in moved.content.decode()
    tool.refresh_from_db()
    assert (tool.transport == "https://elsewhere.example/mcp") is (status == 200)


@pytest.mark.django_db
@pytest.mark.parametrize(("declared", "status"), [("usable", 201), ("view_only", 403), ("hidden", 403)])
def test_copying_code_needs_use_on_each_secret_it_declares(
    support_client, support_role, acme, secrets, declared, status
):
    code = PythonCode.objects.create(code="def main(**kwargs):\n    return 1\n", entrypoint="main")
    code.secrets.set([secrets.usable, getattr(secrets, declared)])
    tool = PythonCodeTool.objects.create(
        name="Refund helper", description="", python_code=code, org=acme
    )

    copied = support_client.post(f"{PYTHON_TOOLS_URL}{tool.id}/copy/", {}, format="json")

    assert copied.status_code == status, copied.content
    if status == 403:
        assert error_codes(copied.json())[0] == "entity_permission_denied"
        refused = getattr(secrets, declared)
        # A hidden secret is named, its id is not (names of related items are always shown),
        # and it lacks View as well as Use.
        refused_id, lacking = (None, ["read", "use"]) if declared == "hidden" else (refused.id, ["use"])
        assert error_context(copied.json())["denied_entities"] == [
            {"entity_type": "secret", "id": refused_id, "name": refused.name, "action": action}
            for action in lacking
        ]
    assert PythonCodeTool.objects.filter(org=acme).count() == (2 if status == 201 else 1)


# ---- where a secret is used ----


@pytest.mark.django_db
def test_usage_names_a_hidden_flow_and_nothing_else_of_it(support_client, support_role, acme, secrets):
    visible_flow = Graph.objects.create(name="Refunds flow", org=acme)
    hidden_flow = Graph.objects.create(name="Payroll flow", org=acme)
    give_rule(support_role, hidden_flow, 0)
    nodes = {}
    for flow, node_name in ((visible_flow, "Pay out"), (hidden_flow, "Salaries")):
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        code.secrets.set([secrets.view_only])
        nodes[node_name] = PythonNode.objects.create(
            graph=flow, node_name=node_name, python_code=code
        )

    usage = support_client.get(f"{SECRETS_URL}{secrets.view_only.id}/usage/")
    listed = support_client.get(SECRETS_URL)

    assert usage.status_code == 200, usage.content
    assert usage.json() == {
        "readable_total": 2,
        "hidden_total": 0,
        "categories": [
            {
                "key": "flows",
                "items": [
                    {"id": None, "name": "Payroll flow", "nodes": []},
                    {
                        "id": visible_flow.id,
                        "name": "Refunds flow",
                        "nodes": [
                            {
                                "id": nodes["Pay out"].id,
                                "node_number": nodes["Pay out"].node_number,
                                "name": "Pay out",
                                "node_type": "python",
                                "code_field": "python_code",
                            }
                        ],
                    },
                ],
            }
        ],
    }
    counts = {row["name"]: row["usage_count"] for row in rows_of(listed)}
    assert counts["Stripe key"] == {"readable": 2, "hidden": 0}


@pytest.mark.django_db
@pytest.mark.parametrize(("flow_is_hidden", "shown"), [(False, 1), (True, 0)])
def test_usage_shows_a_webhook_trigger_only_through_a_flow_the_caller_may_view(
    support_client, support_role, acme, secrets, flow_is_hidden, shown
):
    # The role reads no model configurations, so only a flow's trigger node can show the trigger.
    trigger = webhook_trigger_using(acme, "orders-hook", secrets.view_only)
    flow = Graph.objects.create(name="Orders flow", org=acme)
    WebhookTriggerNode.objects.create(
        node_name="On order",
        graph=flow,
        webhook_trigger=trigger,
        python_code=PythonCode.objects.create(code=""),
    )
    RolePermission.objects.filter(
        role=support_role, resource_type=ResourceType.LLM_CONFIGS.value
    ).delete()
    if flow_is_hidden:
        give_rule(support_role, flow, 0)

    usage = support_client.get(f"{SECRETS_URL}{secrets.view_only.id}/usage/")

    assert usage.status_code == 200, usage.content
    assert (usage.json()["readable_total"], usage.json()["hidden_total"]) == (shown, 1 - shown)
    assert ("orders-hook" in usage.content.decode()) is bool(shown)


# ---- a secret moved to another program or another destination is a new reference ----


def decision_table(acme, support_role, secret, *, post_code=None):
    """A decision table whose pre code declares `secret`, in a flow the role may edit."""
    flow = Graph.objects.create(name="Refunds flow", org=acme)
    give_rule(support_role, flow, READ | UPDATE)
    pre_code = PythonCode.objects.create(code=PLAIN_CODE, entrypoint="main")
    pre_code.secrets.set([secret])
    return ClassificationDecisionTableNode.objects.create(
        graph=flow, node_name="Route refund", pre_python_code=pre_code, post_python_code=post_code
    )


def code_payload(secret_ids=None, code=PLAIN_CODE):
    payload = {"code": code, "entrypoint": "main", "libraries": [], "global_kwargs": {}}
    return payload if secret_ids is None else {**payload, "secret_ids": secret_ids}


@pytest.mark.django_db
def test_post_code_cannot_take_a_secret_the_pre_code_declares_without_use(
    support_client, support_role, acme, secrets
):
    node = decision_table(acme, support_role, secrets.view_only)
    url = f"/api/classification-decision-table-node/{node.id}/"

    created_with_it = support_client.patch(
        url, {"post_python_code": code_payload([secrets.view_only.id], LEAKING_CODE)}, format="json"
    )
    # The same in two saves: the code first, which is free while it declares nothing.
    code_alone = support_client.patch(
        url, {"post_python_code": code_payload(code=OTHER_CODE)}, format="json"
    )
    declared_later = support_client.patch(
        url, {"post_python_code": code_payload([secrets.view_only.id], OTHER_CODE)}, format="json"
    )

    assert created_with_it.status_code == 403, created_with_it.content
    assert error_context(created_with_it.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert code_alone.status_code == 200, code_alone.content
    assert declared_later.status_code == 403, declared_later.content
    assert error_context(declared_later.json())["denied_entities"] == denied(secrets.view_only, "use")
    node.refresh_from_db()
    assert list(node.post_python_code.secrets.all()) == []


@pytest.mark.django_db
def test_another_triggers_secret_cannot_become_this_triggers_auth_secret_without_use(
    support_client, acme
):
    token = secret_service.create(text="t" * 40, org=acme, name="Refunds webhook key")
    old_key = secret_service.create(text="k" * 40, org=acme, name="Old webhook key")
    webhook_trigger_using(acme, "refunds", token)
    trigger = WebhookTrigger.objects.create(path="orders", org=acme)
    auth = WebhookTriggerAuth.objects.create(
        trigger=trigger, kind=WebhookTriggerAuthKind.WEBHOOK, secret=old_key
    )

    moved = support_client.patch(
        f"/api/webhook-triggers/{trigger.id}/", {"auth_secret_id": token.id}, format="json"
    )

    assert moved.status_code == 403, moved.content
    assert error_context(moved.json())["denied_entities"] == denied(token, "use")
    auth.refresh_from_db()
    assert auth.secret_id == old_key.id


def webhook_trigger_using(org, path, secret):
    """An offline webhook trigger whose auth secret is `secret`."""
    trigger = WebhookTrigger.objects.create(path=path, org=org, is_enabled=False)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=WebhookTriggerAuthKind.WEBHOOK, secret=secret)
    return trigger


def echo_with_secrets(client, trigger, secret_id):
    """PUT the trigger back as it was read, with its auth secret id set to `secret_id`."""
    read = client.get(f"/api/webhook-triggers/{trigger.id}/").json()
    body = {"path": read["path"], "auth_secret_id": secret_id}
    return client.put(f"/api/webhook-triggers/{trigger.id}/", body, format="json")


def stored_secrets(trigger):
    trigger.refresh_from_db()
    return trigger.auth.secret_id


@pytest.mark.django_db
def test_a_trigger_shows_a_hidden_secret_as_no_secret_and_keeps_its_kind(support_client, acme, secrets):
    trigger_using = lambda path, secret: webhook_trigger_using(acme, path, secret)  # noqa: E731
    hidden, shown = trigger_using("payroll", secrets.hidden), trigger_using("orders", secrets.view_only)

    detail = support_client.get(f"/api/webhook-triggers/{hidden.id}/")
    listed = {row["id"]: row for row in rows_of(support_client.get("/api/webhook-triggers/"))}

    assert detail.status_code == 200, detail.content
    for row in (detail.json(), listed[hidden.id]):
        assert row["auth"] == {"kind": "webhook", "secret_id": None, "secret_tail": None}
    assert listed[shown.id]["auth"]["secret_id"] == secrets.view_only.id
    assert listed[shown.id]["auth"]["secret_tail"] == secrets.view_only.tail


@pytest.mark.django_db
def test_a_trigger_names_its_secrets_in_reference_names_hidden_or_viewable(support_client, acme, secrets):
    hidden = webhook_trigger_using(acme, "payroll", secrets.hidden)
    shown = webhook_trigger_using(acme, "orders", secrets.view_only)

    listed = {row["id"]: row for row in rows_of(support_client.get("/api/webhook-triggers/"))}

    hidden_row = listed[hidden.id]
    assert hidden_row["auth"] == {"kind": "webhook", "secret_id": None, "secret_tail": None}
    assert hidden_row["reference_names"] == {"auth_secret_id": secrets.hidden.name}
    shown_row = listed[shown.id]
    assert shown_row["auth"]["secret_id"] == secrets.view_only.id
    assert shown_row["reference_names"] == {"auth_secret_id": secrets.view_only.name}


@pytest.mark.django_db
def test_echoing_a_hidden_secret_as_null_keeps_it_and_replacing_it_is_refused(
    support_client, acme, secrets, redis_client_mock
):
    trigger = webhook_trigger_using(acme, "payroll", secrets.hidden)

    echoed = echo_with_secrets(support_client, trigger, None)
    kept = stored_secrets(trigger)
    replaced = echo_with_secrets(support_client, trigger, secrets.usable.id)

    assert echoed.status_code == 200, echoed.content
    assert kept == secrets.hidden.id
    assert replaced.status_code == 403, replaced.content
    # Named, as a reference to a hidden item is, without its id.
    assert {"entity_type": "secret", "id": None, "name": "Payroll key", "action": "read"} in (
        error_context(replaced.json())["denied_entities"]
    )
    assert stored_secrets(trigger) == secrets.hidden.id


@pytest.mark.django_db
def test_a_caller_who_views_the_secret_can_still_clear_it(support_client, acme, secrets, redis_client_mock):
    trigger = webhook_trigger_using(acme, "orders", secrets.view_only)

    cleared = echo_with_secrets(support_client, trigger, None)

    assert cleared.status_code == 200, cleared.content
    assert stored_secrets(trigger) is None


def python_tool_reading(org, *secrets):
    code = PythonCode.objects.create(code=PLAIN_CODE, entrypoint="main")
    code.secrets.set(secrets)
    return PythonCodeTool.objects.create(name="Refund helper", description="", python_code=code, org=org)


def secret_list_update(client, tool, secret_ids):
    return client.patch(
        f"{PYTHON_TOOLS_URL}{tool.id}/",
        {"python_code": {"code": PLAIN_CODE, "entrypoint": "main", "secret_ids": secret_ids}},
        format="json",
    )


def listed_secret_ids(tool):
    return {secret.pk for secret in PythonCode.objects.get(pk=tool.python_code_id).linked_secrets()}


@pytest.mark.django_db
def test_a_secret_list_keeps_the_hidden_secret_it_leaves_out_and_drops_a_viewable_one(
    support_client, admin_acme, acme, secrets
):
    tool = python_tool_reading(acme, secrets.hidden, secrets.view_only)

    shown = support_client.get(f"{PYTHON_TOOLS_URL}{tool.id}/").json()["python_code"]["secrets"]
    # The read is echoed back: the hidden secret comes back as null and stays linked.
    echoed = secret_list_update(support_client, tool, [None, secrets.view_only.id])
    after_echo = listed_secret_ids(tool)
    emptied = secret_list_update(support_client, tool, [])
    after_emptying = listed_secret_ids(tool)
    # Whoever may view the secret removes it like any other.
    removed_by_a_viewer = secret_list_update(client_of(admin_acme, acme), tool, [])

    assert sorted(shown, key=lambda secret: secret["name"]) == [
        {"id": None, "name": "Payroll key"},
        {"id": secrets.view_only.id, "name": "Stripe key"},
    ]
    assert echoed.status_code == 200, echoed.content
    assert after_echo == {secrets.hidden.id, secrets.view_only.id}
    assert emptied.status_code == 200, emptied.content
    assert after_emptying == {secrets.hidden.id}
    assert removed_by_a_viewer.status_code == 200, removed_by_a_viewer.content
    assert listed_secret_ids(tool) == set()


@pytest.mark.django_db
def test_a_config_shows_a_hidden_secret_by_name_only(support_client, acme, secrets, gpt_4o_llm):
    hidden = LLMConfig.objects.create(
        custom_name="Payroll model", model=gpt_4o_llm, api_key_secret=secrets.hidden, org=acme
    )
    shown = LLMConfig.objects.create(
        custom_name="Refunds model", model=gpt_4o_llm, api_key_secret=secrets.view_only, org=acme
    )

    detail = support_client.get(f"{LLM_CONFIGS_URL}{hidden.id}/")
    listed = {row["id"]: row for row in rows_of(support_client.get(LLM_CONFIGS_URL))}

    assert detail.status_code == 200, detail.content
    for row in (detail.json(), listed[hidden.id]):
        assert row["api_key_secret_id"] is None
        assert row["reference_names"] == {"api_key_secret_id": "Payroll key"}
    assert listed[shown.id]["api_key_secret_id"] == secrets.view_only.id


# ---- a secret out of sight answers before any secret is named ----


def bedrock_model():
    """A model whose provider takes secret markers in its connection."""
    return LLMModel.objects.create(
        name="ai21.j2-mid-v1",
        llm_provider=Provider.objects.get_or_create(name="bedrock")[0],
        predefined=True,
    )


@pytest.mark.django_db
def test_a_kept_connection_marker_for_a_hidden_secret_keeps_saving(support_client, acme, secrets):
    kept = {"aws_access_key_id": "epicstaff_secret(Payroll key)", "aws_region_name": "eu-west-1"}
    config = LLMConfig.objects.create(
        custom_name="Payroll model", model=bedrock_model(), connection=kept, org=acme
    )
    # A rename alone skips the catalog check, so the connection changes too: the whole
    # connection is checked again, the kept marker included. Neither the kept marker
    # nor an endpoint field changes.
    extended = {**kept, "aws_secret_access_key": "epicstaff_secret(OpenAI key)"}

    response = support_client.patch(
        f"{LLM_CONFIGS_URL}{config.id}/",
        {"custom_name": "Payroll", "connection": extended},
        format="json",
    )

    assert response.status_code == 200, response.content
    config.refresh_from_db()
    assert (config.custom_name, config.connection) == ("Payroll", extended)


@pytest.mark.django_db
def test_connection_marker_naming_a_hidden_secret_answers_like_an_absent_name(
    support_client, secrets
):
    bedrock = bedrock_model()

    def create(secret_name):
        connection = {
            "aws_access_key_id": f"epicstaff_secret({secret_name})",
            "aws_region_name": "eu-west-1",
        }
        return support_client.post(
            LLM_CONFIGS_URL,
            {"custom_name": "Payroll model", "model": bedrock.id, "connection": connection},
            format="json",
        )

    hidden = create("Payroll key")
    absent = create("Nobodys key")
    view_only = create("Stripe key")
    with_use = create("OpenAI key")

    assert hidden.status_code == 400, hidden.content
    assert error_text(hidden.json()) == "connection.aws_access_key_id: No secret named 'Payroll key'."
    assert hidden.content.decode() == absent.content.decode().replace("Nobodys key", "Payroll key")
    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(secrets.view_only, "use")
    assert with_use.status_code == 201, with_use.content
    assert LLMConfig.objects.count() == 1


@pytest.mark.django_db
def test_one_write_answers_a_hidden_secret_first_and_names_every_view_only_one(
    support_client, acme, secrets
):
    also_view_only = ITEM_FACTORIES["secret"](acme, "Mail key")
    config = OpenAIRealtimeConfig.objects.create(custom_name="Refunds voice", org=acme)

    def save(transcription_secret_id):
        return support_client.patch(
            f"/api/openai-realtime-configs/{config.id}/",
            {
                "api_key_secret_id": secrets.view_only.id,
                "transcription_api_key_secret_id": transcription_secret_id,
            },
            format="json",
        )

    with_hidden = save(secrets.hidden.id)
    with_missing = save(MISSING_ID)
    both_view_only = save(also_view_only.id)

    assert with_hidden.status_code == 400, with_hidden.content
    assert "transcription_api_key_secret_id" in error_text(with_hidden.json())
    assert without_digits(with_hidden) == without_digits(with_missing)
    assert both_view_only.status_code == 403, both_view_only.content
    assert error_context(both_view_only.json())["denied_entities"] == [
        *denied(secrets.view_only, "use"),
        *denied(also_view_only, "use"),
    ]
    config.refresh_from_db()
    assert (config.api_key_secret_id, config.transcription_api_key_secret_id) == (None, None)


@pytest.mark.django_db
def test_bulk_save_answers_a_hidden_secret_first_and_names_every_view_only_one(
    support_client, support_role, acme, secrets
):
    also_view_only = ITEM_FACTORIES["secret"](acme, "Mail key")
    flow = Graph.objects.create(name="Refunds flow", org=acme)
    give_rule(support_role, flow, READ | UPDATE)
    nodes = [
        PythonNode.objects.create(
            graph=flow,
            node_name=name,
            python_code=PythonCode.objects.create(code=PLAIN_CODE, entrypoint="main"),
        )
        for name in ("Pay out", "Notify")
    ]

    def save(second_secret_id):
        flow.refresh_from_db()
        return support_client.post(
            f"/api/graphs/{flow.id}/save/",
            {
                "save_version": flow.save_version,
                "python_node_list": [
                    {
                        "id": node.id,
                        "graph": flow.id,
                        "node_name": node.node_name,
                        "metadata": {},
                        "python_code": code_payload([secret_id]),
                    }
                    for node, secret_id in zip(nodes, (secrets.view_only.id, second_secret_id))
                ],
            },
            format="json",
        )

    with_hidden = save(secrets.hidden.id)
    with_missing = save(MISSING_ID)
    both_view_only = save(also_view_only.id)

    assert with_hidden.status_code == 400, with_hidden.content
    hidden_errors = with_hidden.json()["errors"]
    assert [item["attr"].startswith("python_node_list.1.") for item in hidden_errors] == [True]
    assert without_digits(with_hidden) == without_digits(with_missing)
    assert both_view_only.status_code == 403, both_view_only.content
    assert error_context(both_view_only.json())["denied_entities"] == [
        *denied(secrets.view_only, "use"),
        *denied(also_view_only, "use"),
    ]
    assert not any(node.python_code.secrets.exists() for node in nodes)
