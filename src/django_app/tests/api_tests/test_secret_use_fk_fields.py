"""Every write path that links a secret to a row gates a change of that link behind secrets:USE.

A resend of the stored value is free, a holder of secrets:USE may change it, and a refused
write leaves the stored link as it was.
"""

import pytest

from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMModel
from tables.models import SystemOneConfig
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Graph,
    PythonNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.llm_models import (
    RealtimeConfig,
    RealtimeModel,
    RealtimeTranscriptionConfig,
    RealtimeTranscriptionModel,
)
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCode, PythonCodeTool
from tables.models.realtime_models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from tables.models.webhook_models import RealtimeChannel, TwilioChannel
from tables.serializers.model_serializers import PythonCodeSerializer
from tables.services.secrets import secret_service


@pytest.fixture
def secret_b(default_org):
    return secret_service.create(text="sk-fkuse-b", org=default_org, name="FKUSE_SECRET_B")


@pytest.fixture
def embedding_config_pointing_at_secret_a(embedding_model, default_org, secret_a) -> EmbeddingConfig:
    return EmbeddingConfig.objects.create(
        custom_name="fkuse-embedding-config", model=embedding_model, api_key_secret=secret_a, org=default_org
    )


@pytest.fixture
def realtime_config_pointing_at_secret_a(openai_realtime_model, default_org, secret_a) -> RealtimeConfig:
    return RealtimeConfig.objects.create(
        custom_name="fkuse-realtime-config",
        realtime_model=openai_realtime_model,
        api_key_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def realtime_transcription_config_pointing_at_secret_a(
    realtime_transcription_model, default_org, secret_a
) -> RealtimeTranscriptionConfig:
    return RealtimeTranscriptionConfig.objects.create(
        custom_name="fkuse-realtime-transcription-config",
        realtime_transcription_model=realtime_transcription_model,
        api_key_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def elevenlabs_config_pointing_at_secret_a(default_org, secret_a) -> ElevenLabsRealtimeConfig:
    return ElevenLabsRealtimeConfig.objects.create(
        custom_name="fkuse-elevenlabs-config", api_key_secret=secret_a, org=default_org
    )


@pytest.fixture
def gemini_config_pointing_at_secret_a(default_org, secret_a) -> GeminiRealtimeConfig:
    return GeminiRealtimeConfig.objects.create(
        custom_name="fkuse-gemini-config", api_key_secret=secret_a, org=default_org
    )


@pytest.fixture
def system_one_config_pointing_at_secret_a(default_org, secret_a) -> SystemOneConfig:
    return SystemOneConfig.objects.create(
        custom_name="fkuse-system-one-config",
        provider="typesafe",
        model_name="jev-1.14.0",
        api_key_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def mcp_tool_pointing_at_secret_a(default_org, secret_a) -> McpTool:
    return McpTool.objects.create(
        name="fkuse-mcp-tool",
        transport="https://example.com/mcp",
        tool_name="search",
        auth_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def openai_realtime_config_pointing_at_secret_a(default_org, secret_a) -> OpenAIRealtimeConfig:
    return OpenAIRealtimeConfig.objects.create(
        custom_name="fkuse-openai-realtime-config",
        api_key_secret=secret_a,
        model_name="gpt-realtime-1.5",
        transcription_model_name="whisper-1",
        transcription_api_key_secret=secret_a,
        org=default_org,
    )


@pytest.fixture
def twilio_channel_pointing_at_secret_a(default_org, secret_a) -> TwilioChannel:
    channel = RealtimeChannel.objects.create(name="fkuse-realtime-channel", org=default_org)
    return TwilioChannel.objects.create(channel=channel, account_sid="AC" + "0" * 32, auth_token_secret=secret_a)


@pytest.fixture
def telegram_trigger_node_pointing_at_secret_a(default_org, secret_a, mock_telegram_service) -> TelegramTriggerNode:
    # mock_telegram_service: the node's post_save signal would call the Telegram API.
    graph = Graph.objects.create(name="fkuse-telegram-graph", org=default_org)
    return TelegramTriggerNode.objects.create(
        node_name="fkuse-telegram-node", graph=graph, telegram_bot_api_key_secret=secret_a
    )


#: (endpoint prefix, guarded field, fixture building a row already linked to `secret_a`).
GATED = [
    ("/api/llm-configs/", "api_key_secret_id", "llm_config_pointing_at_secret_a"),
    ("/api/embedding-configs/", "api_key_secret_id", "embedding_config_pointing_at_secret_a"),
    ("/api/realtime-model-configs/", "api_key_secret_id", "realtime_config_pointing_at_secret_a"),
    (
        "/api/realtime-transcription-model-configs/",
        "api_key_secret_id",
        "realtime_transcription_config_pointing_at_secret_a",
    ),
    ("/api/elevenlabs-realtime-configs/", "api_key_secret_id", "elevenlabs_config_pointing_at_secret_a"),
    ("/api/gemini-realtime-configs/", "api_key_secret_id", "gemini_config_pointing_at_secret_a"),
    ("/api/system-one-configs/", "api_key_secret_id", "system_one_config_pointing_at_secret_a"),
    ("/api/mcp-tools/", "auth_secret_id", "mcp_tool_pointing_at_secret_a"),
    ("/api/openai-realtime-configs/", "api_key_secret_id", "openai_realtime_config_pointing_at_secret_a"),
    (
        "/api/openai-realtime-configs/",
        "transcription_api_key_secret_id",
        "openai_realtime_config_pointing_at_secret_a",
    ),
    ("/api/twilio-channels/", "auth_token_secret_id", "twilio_channel_pointing_at_secret_a"),
    ("/api/telegram-trigger-nodes/", "telegram_bot_api_key_secret_id", "telegram_trigger_node_pointing_at_secret_a"),
]


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint,field,fixture_name", GATED)
class TestFkFieldsAreGated:
    @pytest.mark.parametrize("new_value", ["other", None], ids=["changed", "removed"])
    def test_changing_without_use_is_rejected_and_keeps_the_link(
        self, request, no_use_client_6b, endpoint, field, fixture_name, secret_a, secret_b, new_value
    ):
        instance = request.getfixturevalue(fixture_name)
        # `.pk`, not `.id`: TwilioChannel's primary key is its `channel` one-to-one field.
        response = no_use_client_6b.patch(
            f"{endpoint}{instance.pk}/",
            {field: secret_b.id if new_value == "other" else None},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert response.json()["message"].startswith(f"{field}:")
        instance.refresh_from_db()
        assert getattr(instance, field) == secret_a.id

    def test_resend_is_free_and_a_use_holder_can_change_the_link(
        self, request, no_use_client_6b, use_client_6b, endpoint, field, fixture_name, secret_a, secret_b
    ):
        instance = request.getfixturevalue(fixture_name)

        resent = no_use_client_6b.patch(f"{endpoint}{instance.pk}/", {field: secret_a.id}, format="json")
        changed = use_client_6b.patch(f"{endpoint}{instance.pk}/", {field: secret_b.id}, format="json")

        assert resent.status_code == 200, resent.json()
        assert changed.status_code == 200, changed.json()
        instance.refresh_from_db()
        assert getattr(instance, field) == secret_b.id


@pytest.fixture
def quickstart_openai_seeded(openai_provider):
    """The provider/model rows QuickstartService.quickstart() looks up for provider='openai'."""
    LLMModel.objects.get_or_create(name="gpt-6-luna", llm_provider=openai_provider)
    EmbeddingModel.objects.get_or_create(name="text-embedding-3-small", embedding_provider=openai_provider)
    RealtimeModel.objects.get_or_create(name="test-realtime-model", provider=openai_provider)
    RealtimeTranscriptionModel.objects.get_or_create(name="whisper-1", provider=openai_provider)
    return openai_provider


@pytest.mark.django_db
def test_quickstart_with_an_existing_secret_requires_use(
    no_use_client_6b, use_client_6b, secret_a, quickstart_openai_seeded
):
    body = {"provider": "openai", "api_key_secret_id": secret_a.id}

    refused = no_use_client_6b.post("/api/quickstart/", body, format="json")
    allowed = use_client_6b.post("/api/quickstart/", body, format="json")

    assert refused.status_code == 400, refused.json()
    assert refused.json()["message"].startswith("api_key_secret_id:")
    assert allowed.status_code == 200, allowed.json()


@pytest.mark.django_db
def test_quickstart_with_a_raw_api_key_needs_no_use(no_use_client_6b, quickstart_openai_seeded):
    """A raw api_key makes a new secret, never relinks an existing one."""
    response = no_use_client_6b.post(
        "/api/quickstart/", {"provider": "openai", "api_key": "sk-fkuse-quickstart"}, format="json"
    )

    assert response.status_code == 200, response.json()


def _resend_python_code_payload(*, python_code: PythonCode, secret_ids: list[int]):
    """The nested `python_code` block for a PATCH, unchanged except for `secret_ids`."""
    return {
        "code": python_code.code,
        "entrypoint": python_code.entrypoint,
        "global_kwargs": python_code.global_kwargs,
        "secret_ids": secret_ids,
    }


@pytest.mark.django_db
def test_removing_the_m2m_secret_without_use_is_rejected(
    no_use_client_6b, python_code_tool_pointing_at_secret_a, secret_a
):
    tool = python_code_tool_pointing_at_secret_a
    response = no_use_client_6b.patch(
        f"/api/python-code-tool/{tool.pk}/",
        {"python_code": _resend_python_code_payload(python_code=tool.python_code, secret_ids=[])},
        format="json",
    )

    assert response.status_code == 400, response.json()
    assert "secret_ids" in response.json()["message"]
    tool.python_code.refresh_from_db()
    assert list(tool.python_code.secrets.values_list("id", flat=True)) == [secret_a.id]


TOOL_WITH_SECRET = {
    "name": "fkuse-create-tool",
    "description": "fkuse create",
    "variables": [],
    "python_code": {
        "code": "def main(**kwargs):\n    return 1\n",
        "entrypoint": "main",
        "libraries": [],
        "global_kwargs": {},
    },
}


@pytest.mark.django_db
def test_creating_a_tool_declaring_a_secret_needs_use(no_use_client_6b, use_client_6b, secret_a):
    body = {**TOOL_WITH_SECRET, "python_code": {**TOOL_WITH_SECRET["python_code"], "secret_ids": [secret_a.id]}}

    refused = no_use_client_6b.post("/api/python-code-tool/", body, format="json")
    assert refused.status_code == 400, refused.json()
    assert "secret_ids" in refused.json()["message"]
    assert not PythonCodeTool.objects.filter(name="fkuse-create-tool").exists()

    allowed = use_client_6b.post("/api/python-code-tool/", body, format="json")
    assert allowed.status_code == 201, allowed.json()
    tool = PythonCodeTool.objects.get(name="fkuse-create-tool")
    assert list(tool.python_code.secrets.values_list("id", flat=True)) == [secret_a.id]


# ---------------------------------------------------------------------------
# PythonCode.secret_ids under every parent that nests a PythonCode. Changing the
# declaration needs secrets:USE, and so does changing the code of a PythonCode that
# declares secrets, as the code reads them; resending it unchanged is free.
# ---------------------------------------------------------------------------

_PYTHON_CODE_TEXT = "def main(**kwargs):\n    return 1\n"


def _python_code_declaring(secret) -> PythonCode:
    python_code = PythonCode.objects.create(code=_PYTHON_CODE_TEXT, entrypoint="main")
    python_code.secrets.set([secret])
    return python_code


def _python_code_payload(*, code=_PYTHON_CODE_TEXT, secret_ids=None) -> dict:
    """A full nested `python_code` block; `secret_ids` is left out when None."""
    payload = {"code": code, "entrypoint": "main", "libraries": [], "global_kwargs": {}}
    if secret_ids is not None:
        payload["secret_ids"] = secret_ids
    return payload


@pytest.fixture
def python_code_parent_graph(default_org) -> Graph:
    return Graph.objects.create(name="fkuse-python-code-graph", org=default_org)


@pytest.fixture
def python_node_declaring_secret_a(python_code_parent_graph, secret_a) -> PythonNode:
    return PythonNode.objects.create(
        graph=python_code_parent_graph,
        node_name="fkuse-python-node",
        python_code=_python_code_declaring(secret_a),
    )


@pytest.fixture
def webhook_trigger_node_declaring_secret_a(
    python_code_parent_graph, secret_a
) -> WebhookTriggerNode:
    return WebhookTriggerNode.objects.create(
        graph=python_code_parent_graph,
        node_name="fkuse-webhook-node",
        python_code=_python_code_declaring(secret_a),
    )


@pytest.fixture
def cdt_node_declaring_secret_a(
    python_code_parent_graph, secret_a
) -> ClassificationDecisionTableNode:
    return ClassificationDecisionTableNode.objects.create(
        graph=python_code_parent_graph,
        node_name="fkuse-cdt-node",
        pre_python_code=_python_code_declaring(secret_a),
        post_python_code=_python_code_declaring(secret_a),
    )


#: (endpoint prefix, attribute nesting the PythonCode, fixture building a parent
#: whose PythonCode declares `secret_a`).
PYTHON_CODE_PARENTS = [
    ("/api/pythonnodes/", "python_code", "python_node_declaring_secret_a"),
    ("/api/webhook-trigger-nodes/", "python_code", "webhook_trigger_node_declaring_secret_a"),
    (
        "/api/classification-decision-table-node/",
        "pre_python_code",
        "cdt_node_declaring_secret_a",
    ),
    (
        "/api/classification-decision-table-node/",
        "post_python_code",
        "cdt_node_declaring_secret_a",
    ),
    ("/api/python-code-tool/", "python_code", "python_code_tool_pointing_at_secret_a"),
]


def _declared_ids(parent, attribute) -> list[int]:
    python_code = getattr(parent, attribute)
    return list(python_code.secrets.values_list("id", flat=True))


@pytest.mark.django_db
@pytest.mark.parametrize("endpoint,attribute,fixture_name", PYTHON_CODE_PARENTS)
class TestPythonCodeDeclarationIsGatedInEveryParent:
    def test_changing_the_declaration_without_use_is_rejected(
        self, request, no_use_client_6b, endpoint, attribute, fixture_name, secret_a, secret_b
    ):
        parent = request.getfixturevalue(fixture_name)

        response = no_use_client_6b.patch(
            f"{endpoint}{parent.pk}/",
            {attribute: _python_code_payload(secret_ids=[secret_b.id])},
            format="json",
        )

        assert response.status_code == 400, response.json()
        message = response.json()["message"]
        assert f"{attribute}: secret_ids:" in message
        parent.refresh_from_db()
        assert _declared_ids(parent, attribute) == [secret_a.id]

    def test_editing_code_of_python_code_with_secrets_without_use_is_refused(
        self, request, no_use_client_6b, endpoint, attribute, fixture_name, secret_a
    ):
        parent = request.getfixturevalue(fixture_name)
        code_before = getattr(parent, attribute).code
        code_reading_the_secret = 'def main(**kwargs):\n    return get_secret("FKUSE_SECRET_A")'

        response = no_use_client_6b.patch(
            f"{endpoint}{parent.pk}/",
            {attribute: _python_code_payload(code=code_reading_the_secret)},
            format="json",
        )

        assert response.status_code == 400, response.json()
        assert response.json()["message"].startswith(f"{attribute}: code: ")
        python_code = getattr(parent, attribute)
        python_code.refresh_from_db()
        assert python_code.code == code_before
        assert _declared_ids(parent, attribute) == [secret_a.id]

    def test_use_holder_can_change_the_declaration_and_the_code(
        self, request, use_client_6b, endpoint, attribute, fixture_name, secret_b
    ):
        parent = request.getfixturevalue(fixture_name)
        code_reading_the_secret = 'def main(**kwargs):\n    return get_secret("FKUSE_SECRET_B")'

        response = use_client_6b.patch(
            f"{endpoint}{parent.pk}/",
            {attribute: _python_code_payload(code=code_reading_the_secret, secret_ids=[secret_b.id])},
            format="json",
        )

        assert response.status_code == 200, response.json()
        parent.refresh_from_db()
        python_code = getattr(parent, attribute)
        python_code.refresh_from_db()
        assert python_code.code == code_reading_the_secret
        assert _declared_ids(parent, attribute) == [secret_b.id]


#: (bulk-save list key, attribute nesting the PythonCode, fixture building a node
#: whose PythonCode declares `secret_a`).
PYTHON_CODE_BULK_NODES = [
    ("python_node_list", "python_code", "python_node_declaring_secret_a"),
    ("webhook_trigger_node_list", "python_code", "webhook_trigger_node_declaring_secret_a"),
    (
        "classification_decision_table_node_list",
        "pre_python_code",
        "cdt_node_declaring_secret_a",
    ),
    (
        "classification_decision_table_node_list",
        "post_python_code",
        "cdt_node_declaring_secret_a",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize("list_key,attribute,fixture_name", PYTHON_CODE_BULK_NODES)
def test_bulk_save_declaration_change_without_use_is_rejected_per_node(
    request,
    no_use_client_6b,
    python_code_parent_graph,
    list_key,
    attribute,
    fixture_name,
    secret_a,
    secret_b,
):
    node = request.getfixturevalue(fixture_name)
    graph = python_code_parent_graph
    graph.refresh_from_db()
    before = graph.save_version

    response = no_use_client_6b.post(
        f"/api/graphs/{graph.id}/save/",
        {
            "save_version": graph.save_version,
            list_key: [
                {
                    "id": node.id,
                    "graph": graph.id,
                    "node_name": node.node_name,
                    "metadata": {},
                    attribute: _python_code_payload(secret_ids=[secret_b.id]),
                }
            ],
        },
        format="json",
    )

    assert response.status_code == 400, response.json()
    [item] = response.json()["errors"][list_key]
    assert item["index"] == 0
    assert list(item["errors"][attribute]) == ["secret_ids"]
    graph.refresh_from_db()
    node.refresh_from_db()
    assert graph.save_version == before
    assert _declared_ids(node, attribute) == [secret_a.id]


def _frontend_python_code(python_code: PythonCode, list_key: str) -> dict:
    """The nested code block the flow editor resends for an untouched node (`utils/save/payload.ts`).

    A Python or webhook trigger node sends back the code as the API read it, plus
    `secret_ids`; a classification decision table builds its pre and post blocks from
    a few fields and leaves `venv_id` out.
    """
    read = dict(PythonCodeSerializer(python_code).data)
    read["secret_ids"] = [secret["id"] for secret in read["secrets"]]
    if list_key != "classification_decision_table_node_list":
        return read
    return {
        key: read[key]
        for key in ("code", "entrypoint", "global_kwargs", "secret_ids", "execution_timeout")
    }


@pytest.mark.django_db
@pytest.mark.parametrize("list_key,attribute,fixture_name", PYTHON_CODE_BULK_NODES)
def test_bulk_save_moving_and_renaming_a_declaring_node_without_use_is_accepted(
    request,
    no_use_client_6b,
    python_code_parent_graph,
    list_key,
    attribute,
    fixture_name,
    secret_a,
):
    """Every save resends each node's code: an unchanged resend must not need secrets:USE."""
    node = request.getfixturevalue(fixture_name)
    stored = {
        # Stored with a trailing newline, which the serializer trims off the resend.
        "code": "def run(**kwargs):\n    return kwargs\n",
        "entrypoint": "run",
        "global_kwargs": {"region": "eu", "retries": 3},
    }
    PythonCode.objects.filter(pk=getattr(node, attribute).pk).update(**stored)
    python_code = getattr(node, attribute)
    python_code.refresh_from_db()
    graph = python_code_parent_graph
    graph.refresh_from_db()

    response = no_use_client_6b.post(
        f"/api/graphs/{graph.id}/save/",
        {
            "save_version": graph.save_version,
            list_key: [
                {
                    "id": node.id,
                    "graph": graph.id,
                    "node_name": "moved and renamed",
                    "metadata": {"position": {"x": 320, "y": 180}},
                    attribute: _frontend_python_code(python_code, list_key),
                }
            ],
        },
        format="json",
    )

    assert response.status_code == 200, response.json()
    node.refresh_from_db()
    python_code.refresh_from_db()
    assert node.node_name == "moved and renamed"
    assert (python_code.entrypoint, python_code.global_kwargs) == ("run", stored["global_kwargs"])
    assert _declared_ids(node, attribute) == [secret_a.id]
