"""The places of an export file that name the secret linked to an entity.

Shared by the tests of the names' transfer and of what the imported triggers then do. A
`LinkedSecretSite` is one name key of a file: it creates an entity linked to a secret,
exports it in or beside a flow, and reads what the import linked.
"""

import json
from collections.abc import Callable
from dataclasses import dataclass

import pytest
import requests

from ai_models.models import (
    DecisionConfig,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from import_export.enums import EntityType
from import_export.registry import entity_registry
from import_export.services.export_service import ExportService
from rbac.models.enums import Permission, ResourceType
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from tables.models import Graph, Secret, TelegramTriggerNode, WebhookTrigger
from tables.models.webhook_models import WebhookTriggerAuth
from tables.services.secrets import secret_service
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.import_export_tests.secret_marker_sites import export_flow
from tools.models import McpTool

LINKED_NAME = "LINKED_KEY"
NOT_IN_THE_FILE = "not in the file"


def linkable_secret(org, name: str = LINKED_NAME, value: str | None = None, **fields) -> Secret:
    """A secret whose value any of the sites can use, a webhook trigger of either kind included."""
    return secret_service.create(
        text=value or f"{name}-value-0123456789-0123456789", org=org, name=name, **fields
    )


# ── entities ─────────────────────────────────────────────────────────────────


def llm_config(org, secret=None, custom_name: str = "Linked LLM") -> LLMConfig:
    model = LLMModel.objects.create(
        name="linked-model",
        llm_provider=Provider.objects.get_or_create(name="openai")[0],
        is_custom=True,
        org=org,
    )
    return LLMConfig.objects.create(
        custom_name=custom_name, model=model, api_key_secret=secret, org=org
    )


def _embedding_config(org, secret=None) -> EmbeddingConfig:
    model = EmbeddingModel.objects.create(
        name="linked-embedder",
        embedding_provider=Provider.objects.get_or_create(name="openai")[0],
        is_custom=True,
        org=org,
    )
    return EmbeddingConfig.objects.create(
        custom_name="Linked embedding", model=model, api_key_secret=secret, org=org
    )


def decision_config(org, secret=None) -> DecisionConfig:
    return DecisionConfig.objects.create(
        custom_name="Linked decider",
        provider="typesafe",
        model_name="typesafe/jev-1.14.0",
        api_key_secret=secret,
        org=org,
    )


def _mcp_tool(org, secret=None) -> McpTool:
    return McpTool.objects.create(
        name="Linked MCP tool",
        transport="https://mcp.example.com/sse",
        tool_name="search",
        auth_secret=secret,
        org=org,
    )


def telegram_node(
    org, bot_key=None, *, trigger: WebhookTrigger | None = None
) -> TelegramTriggerNode:
    return TelegramTriggerNode.objects.create(
        graph=Graph.objects.create(name="Telegram flow", org=org),
        node_name="Linked bot",
        webhook_trigger=trigger or WebhookTrigger.objects.create(path="linked-bot-path", org=org),
        telegram_bot_api_key_secret=bot_key,
    )


def trigger_with_auth(org, kind: str, secret=None, path: str = "linked-path") -> WebhookTrigger:
    trigger = WebhookTrigger.objects.create(path=path, org=org)
    WebhookTriggerAuth.objects.create(trigger=trigger, kind=kind, secret=secret)
    return trigger


# ── files ────────────────────────────────────────────────────────────────────


def export_beside_a_flow(entity_type: EntityType, *instances) -> dict:
    """A flow file carrying `instances` and their dependencies beside a flow of their organization."""
    org_id = instances[0].org_id
    exported = ExportService(entity_registry).export_entities(
        entity_type,
        [instance.pk for instance in instances],
        org_id=org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    return {
        **exported.data,
        **export_flow(Graph.objects.create(name="Linked flow", org_id=org_id)),
    }


# ── sites ────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class LinkedSecretSite:
    """One key of a file that names a linked secret.

    Attributes:
        entity_type: The type of the entity linked to the secret.
        owner_name: The name of that entity, as `missing_secrets` gives it.
        name_key: The file's key holding the secret's name.
        create: Creates the entity, linked to the given secret, in the given organization.
        linked_rows: The rows of an organization that hold the link, on `foreign_key`.
        foreign_key: The model field of `linked_rows` linking the secret.
        auth_kind: For a webhook trigger, the kind of its auth.
    """

    id: str
    entity_type: EntityType
    owner_name: str
    name_key: str
    create: Callable
    linked_rows: Callable
    foreign_key: str
    auth_kind: str | None = None

    def file(self, org, secret=None) -> dict:
        """The flow file of a new entity of `org` linked to `secret`."""
        entity = self.create(org, secret)
        if self.entity_type == EntityType.TELEGRAM_TRIGGER_NODE:
            return export_flow(entity.graph)
        return export_beside_a_flow(self.entity_type, entity)

    def entry(self, export_data: dict) -> dict:
        """The entity's entry in the file."""
        if self.entity_type == EntityType.TELEGRAM_TRIGGER_NODE:
            [flow] = export_data[EntityType.GRAPH]
            [entry] = [
                node for node in flow["nodes"] if node["node_type"] == self.entity_type.value
            ]
        else:
            [entry] = export_data[self.entity_type]
        return entry

    @property
    def keys(self) -> tuple[str, ...]:
        return (self.name_key, "auth_kind") if self.auth_kind else (self.name_key,)

    def named_in(self, export_data: dict) -> dict:
        """What the entry holds under the keys of this site."""
        entry = self.entry(export_data)
        return {key: entry.get(key, NOT_IN_THE_FILE) for key in self.keys}

    def link(self, org, secret) -> None:
        self.linked_rows(org).update(**{self.foreign_key: secret})

    def linked_secret_ids(self, org) -> list[int]:
        """The secrets linked to the entities of `org`."""
        return list(
            self.linked_rows(org)
            .exclude(**{self.foreign_key: None})
            .values_list(f"{self.foreign_key}_id", flat=True)
        )

    def missing(self, reason: str, secret_name: str = LINKED_NAME) -> dict:
        return {
            "entity_type": self.entity_type.value,
            "name": self.owner_name,
            "field": self.name_key.removesuffix("_name"),
            "secret_name": secret_name,
            "reason": reason,
        }


def _config_site(
    site_id, entity_type, model, custom_name, create, foreign_key="api_key_secret"
) -> LinkedSecretSite:
    return LinkedSecretSite(
        id=site_id,
        entity_type=entity_type,
        owner_name=custom_name,
        name_key=f"{foreign_key}_name",
        create=create,
        linked_rows=lambda org: model.objects.filter(org=org),
        foreign_key=foreign_key,
    )


def _voice_config_site(
    site_id, entity_type, model, foreign_key="api_key_secret"
) -> LinkedSecretSite:
    return _config_site(
        site_id,
        entity_type,
        model,
        "Linked voice",
        lambda org, secret=None: model.objects.create(
            custom_name="Linked voice", org=org, **{foreign_key: secret}
        ),
        foreign_key,
    )


def _trigger_site(kind: str) -> LinkedSecretSite:
    return LinkedSecretSite(
        id=f"{kind}-trigger-auth",
        entity_type=EntityType.WEBHOOK_TRIGGER,
        owner_name="linked-path",
        name_key="auth_secret_name",
        create=lambda org, secret=None: trigger_with_auth(org, kind, secret),
        linked_rows=lambda org: WebhookTriggerAuth.objects.filter(trigger__org=org),
        foreign_key="secret",
        auth_kind=kind,
    )


LLM_SITE = _config_site("llm-config", EntityType.LLM_CONFIG, LLMConfig, "Linked LLM", llm_config)
EMBEDDING_SITE = _config_site(
    "embedding-config",
    EntityType.EMBEDDING_CONFIG,
    EmbeddingConfig,
    "Linked embedding",
    _embedding_config,
)
OPENAI_VOICE_SITE = _voice_config_site(
    "openai-voice", EntityType.OPENAI_REALTIME_CONFIG, OpenAIRealtimeConfig
)
MCP_TOOL_SITE = LinkedSecretSite(
    id="mcp-tool",
    entity_type=EntityType.MCP_TOOL,
    owner_name="Linked MCP tool",
    name_key="auth_secret_name",
    create=_mcp_tool,
    linked_rows=lambda org: McpTool.objects.filter(org=org),
    foreign_key="auth_secret",
)
TELEGRAM_NODE_SITE = LinkedSecretSite(
    id="telegram-node",
    entity_type=EntityType.TELEGRAM_TRIGGER_NODE,
    owner_name="Linked bot",
    name_key="telegram_bot_api_key_secret_name",
    create=telegram_node,
    linked_rows=lambda org: TelegramTriggerNode.objects.filter(graph__org=org),
    foreign_key="telegram_bot_api_key_secret",
)
WEBHOOK_AUTH_SITE = _trigger_site("webhook")
TELEGRAM_AUTH_SITE = _trigger_site("telegram")

LINKED_SECRET_SITES = [
    LLM_SITE,
    EMBEDDING_SITE,
    _config_site(
        "decision-config",
        EntityType.DECISION_CONFIG,
        DecisionConfig,
        "Linked decider",
        decision_config,
    ),
    OPENAI_VOICE_SITE,
    _voice_config_site(
        "openai-voice-transcription",
        EntityType.OPENAI_REALTIME_CONFIG,
        OpenAIRealtimeConfig,
        "transcription_api_key_secret",
    ),
    _voice_config_site(
        "elevenlabs-voice", EntityType.ELEVENLABS_REALTIME_CONFIG, ElevenLabsRealtimeConfig
    ),
    _voice_config_site("gemini-voice", EntityType.GEMINI_REALTIME_CONFIG, GeminiRealtimeConfig),
    MCP_TOOL_SITE,
    TELEGRAM_NODE_SITE,
    WEBHOOK_AUTH_SITE,
    TELEGRAM_AUTH_SITE,
]


@pytest.fixture(params=LINKED_SECRET_SITES, ids=[site.id for site in LINKED_SECRET_SITES])
def site(request) -> LinkedSecretSite:
    return request.param


# ── importers ────────────────────────────────────────────────────────────────


@pytest.fixture
def importer(custom_role_member, org_client_as, acme):
    """Factory → a client of a member of Acme with `secrets_permissions` on secrets and
    everything the files of the sites need besides."""

    def _make(secrets_permissions):
        everything_else = {
            resource: Permission.CREATE | Permission.READ | Permission.UPDATE | Permission.USE
            for resource in (
                ResourceType.FLOWS,
                ResourceType.AGENTS,
                ResourceType.TOOLS,
                ResourceType.LLM_CONFIGS,
                ResourceType.WEBHOOKS,
            )
        }
        user = custom_role_member(
            acme, {**everything_else, ResourceType.SECRETS: secrets_permissions}, "link-importer"
        )
        client = org_client_as(user, acme)
        client.user = user
        return client

    return _make


# ── Telegram ─────────────────────────────────────────────────────────────────


class FakeTelegramApi:
    """Telegram's HTTP API: keeps one webhook per bot and records every call it gets."""

    def __init__(self):
        self.calls: list[str] = []
        self.bots_called: list[str] = []
        self.set_webhook_requests: list[tuple[str, dict]] = []
        self._webhook_by_bot: dict[str, str] = {}

    def __call__(self, method, url, params=None, **kwargs):
        bot, endpoint = url.removeprefix("https://api.telegram.org/bot").rsplit("/", 1)
        self.calls.append(endpoint)
        self.bots_called.append(bot)
        result = True
        if endpoint == "setWebhook":
            self.set_webhook_requests.append((bot, params))
            self._webhook_by_bot[bot] = params["url"]
        elif endpoint == "deleteWebhook":
            self._webhook_by_bot.pop(bot, None)
        elif endpoint == "getWebhookInfo":
            result = {"url": self._webhook_by_bot.get(bot, ""), "pending_update_count": 0}
        response = requests.models.Response()
        response.status_code = 200
        response.url = url
        response._content = json.dumps({"ok": True, "result": result}).encode()
        return response

    def forget_calls(self) -> None:
        """Drop what the test's own setup sent; the webhooks it set stay."""
        self.calls.clear()
        self.bots_called.clear()
        self.set_webhook_requests.clear()


@pytest.fixture
def telegram_api(monkeypatch) -> FakeTelegramApi:
    api = FakeTelegramApi()
    monkeypatch.setattr("tables.services.telegram_trigger_service.requests.request", api)
    return api
