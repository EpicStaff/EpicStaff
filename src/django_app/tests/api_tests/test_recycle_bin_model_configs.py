"""AI model configurations in the recycle bin: what a delete and a restore keep, and what a link
to a binned one allows.

The bin endpoints themselves (permissions, paging, cross-organization 404s) run on every type
through `MODEL_CONFIG_CASES` in test_recycle_bin_api.py.
"""

from collections.abc import Callable
from dataclasses import dataclass

import httpx
import pytest
from agents.models import AgentDefinition
from ai_models.models import (
    DecisionConfig,
    DefaultModels,
    EmbeddingConfig,
    LLMConfig,
    LLMModel,
    Provider,
)
from django.urls import reverse
from import_export.enums import EntityType
from import_export.registry import entity_registry
from knowledge.models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
    NaiveRag,
    NaiveRagDocumentConfig,
    SourceCollection,
)
from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentDefinition,
)
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.models import Graph
from tables.models.flow_assistant_models import FlowAssistant
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
)
from tables.services.secrets import secret_service
from tests.api_tests.bulk_delete_helpers import binned_ids
from tests.api_tests.recycle_bin_cases import MODEL_CONFIG_CASES
from tests.error_envelope import error_codes, error_text
from tests.helpers import UNRESTRICTED_EXPORT_POLICY, data_to_json_file
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("retention_seven_days")]

ROUTES = {
    LLMConfig: "llm-configs",
    EmbeddingConfig: "embedding-configs",
    DecisionConfig: "decision-configs",
    OpenAIRealtimeConfig: "openai-realtime-configs",
    ElevenLabsRealtimeConfig: "elevenlabs-realtime-configs",
    GeminiRealtimeConfig: "gemini-realtime-configs",
}


def _bin(client, config) -> None:
    response = client.delete(f"/api/{ROUTES[type(config)]}/{config.pk}/")
    assert response.status_code == 204, response.content


def _restore(client, config):
    return client.post(f"/api/{ROUTES[type(config)]}/{config.pk}/restore/")


# ---- delete and restore ----


def test_a_restored_llm_config_has_its_settings_and_its_api_key(acme_admin_client, acme):
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)
    secret = secret_service.create(text="sk-live", org=acme, name="OPENAI_KEY")
    config = LLMConfig.objects.create(
        org=acme, custom_name="Main", model=model, parameters={"temperature": 0.3}, api_key_secret=secret
    )
    url = f"/api/llm-configs/{config.pk}/"
    before = acme_admin_client.get(url).json()

    _bin(acme_admin_client, config)
    restored = _restore(acme_admin_client, config)

    assert restored.status_code == 200, restored.content
    after = acme_admin_client.get(url).json()
    # A restore counts as an edit of the item, as in every bin.
    edit_fields = {"last_edited_by", "last_edited_at"}
    assert {name: value for name, value in after.items() if name not in edit_fields} == {
        name: value for name, value in before.items() if name not in edit_fields
    }
    assert (after["parameters"], after["api_key_secret_id"]) == ({"temperature": 0.3}, secret.pk)
    # The recycle bin's own columns stay internal.
    assert not {"active", "soft_deleted_at", "soft_delete_batch"} & set(after)


NEW_MAIN_FIELDS = {
    "llm_config": {"provider": "openai", "model_name": "gpt-4o"},
    "embedding_config": {"provider": "openai", "model_name": "text-embedding-3-small"},
    "decision_config": {
        "provider": "strands_decider",
        "model_name": "strands_decider/strands-decider-2B-hobson-v19",
        "connection": {"base_url": "https://decider.internal.example"},
    },
}


@pytest.mark.parametrize("case", MODEL_CONFIG_CASES, ids=lambda case: case.key)
def test_a_binned_configuration_is_404_until_it_is_restored(acme_admin_client, acme, case):
    config = case.make(acme, "Main")
    url = f"{case.url}{config.pk}/"
    assert acme_admin_client.delete(url).status_code == case.delete_status

    statuses = {
        "GET": acme_admin_client.get(url).status_code,
        "PATCH": acme_admin_client.patch(url, {"custom_name": "New"}, format="json").status_code,
        "PUT": acme_admin_client.put(url, {"custom_name": "New"}, format="json").status_code,
        "DELETE": acme_admin_client.delete(url).status_code,
    }

    assert statuses == {"GET": 404, "PATCH": 404, "PUT": 404, "DELETE": 404}
    assert acme_admin_client.post(f"{url}restore/").status_code == 200
    assert acme_admin_client.get(url).json()["custom_name"] == "Main"


@pytest.mark.parametrize("case", MODEL_CONFIG_CASES, ids=lambda case: case.key)
def test_an_edit_cannot_bin_a_configuration(acme_admin_client, acme, case):
    config = case.make(acme, "Main")
    url = f"{case.url}{config.pk}/"

    response = acme_admin_client.patch(
        url, {"custom_name": "Renamed", "active": False}, format="json"
    )

    assert response.status_code == 200, response.content
    after = acme_admin_client.get(url)
    assert (after.status_code, after.json()["custom_name"]) == (200, "Renamed")


@pytest.mark.parametrize("case", MODEL_CONFIG_CASES, ids=lambda case: case.key)
def test_a_binned_name_is_free_and_a_restore_over_it_is_numbered(acme_admin_client, acme, case):
    Provider.objects.get_or_create(name="openai")
    binned = case.make(acme, "Main")
    assert acme_admin_client.delete(f"{case.url}{binned.pk}/").status_code == case.delete_status

    created = acme_admin_client.post(
        case.url, {"custom_name": "Main", **NEW_MAIN_FIELDS.get(case.key, {})}, format="json"
    )
    restored = acme_admin_client.post(f"{case.url}{binned.pk}/restore/")

    assert created.status_code == 201, created.content
    assert restored.status_code == 200, restored.content
    assert restored.json()["renamed_from"] == "Main"
    assert acme_admin_client.get(f"{case.url}{binned.pk}/").json()["custom_name"] == "Main #2"
    assert acme_admin_client.get(f"{case.url}{created.json()['id']}/").json()["custom_name"] == "Main"


# ---- links to a binned configuration ----


def _llm(org) -> LLMConfig:
    return LLMConfig.objects.create(org=org, custom_name="Linked")


def _embedding(org) -> EmbeddingConfig:
    return EmbeddingConfig.objects.create(org=org, custom_name="Linked")


def _decision(org) -> DecisionConfig:
    return DecisionConfig.objects.create(
        org=org, custom_name="Linked", provider="typesafe", model_name="typesafe/jev-1.14.0"
    )


def _voice(model) -> Callable:
    return lambda org: model.objects.create(org=org, custom_name="Linked")


def _agent(org, **fields) -> str:
    agent = AgentDefinition.objects.create(org=org, name="writer", **fields)
    return f"/api/agent-definitions/{agent.pk}/"


def _table(org, **fields) -> ClassificationDecisionTableNode:
    graph = Graph.objects.create(org=org, name="flow", metadata={"nodes": [], "edges": []})
    return ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt", **fields)


def _table_url(node) -> str:
    return f"/api/classification-decision-table-node/{node.pk}/"


def _table_with_prompt(org, **fields) -> str:
    node = _table(org)
    ClassificationDecisionTablePrompt.objects.create(cdt_node=node, prompt_key="check", **fields)
    return _table_url(node)


def _flow_assistant(org, config) -> str:
    graph = Graph.objects.create(org=org, name="flow")
    FlowAssistant.objects.create(graph=graph, llm_config=config)
    return f"/api/flow-assistants/{graph.pk}/"


def _default_models(org, **fields) -> str:
    DefaultModels.objects.create(org=org, **fields)
    return "/api/default-models/"


def _decision_on_llm(org, config) -> str:
    decision = DecisionConfig.objects.create(
        org=org, custom_name="judge", provider="llm", llm_config=config
    )
    return f"/api/decision-configs/{decision.pk}/"


def _voice_settings(org, **fields) -> str:
    agent = AgentDefinition.objects.create(org=org, name="voice agent")
    RealtimeAgentDefinition.objects.create(agent_definition=agent, **fields)
    return f"/api/realtime-agent-definitions/{agent.pk}/"


@dataclass(frozen=True)
class Link:
    """A writable link to a configuration.

    `make` stores an item of the organization linked to the given configuration (None: to
    nothing) and returns the URL the item is read and saved at.
    """

    id: str
    make_config: Callable
    make: Callable
    field: str
    method: str = "patch"
    prompt_kind: str | None = None

    def save(self, client, url, config_id):
        body = {self.field: config_id}
        if self.prompt_kind:
            body = {"prompt_configs": [{"prompt_key": "check", "kind": self.prompt_kind, **body}]}
        return getattr(client, self.method)(url, body, format="json")

    def read(self, client, url):
        response = client.get(url)
        assert response.status_code == 200, response.content
        body = response.json()
        return (body["prompt_configs"][0] if self.prompt_kind else body)[self.field]


LINKS = [
    Link("agent-main", _llm, lambda org, config: _agent(org, llm_config=config), "llm_config"),
    Link(
        "agent-fallback",
        _llm,
        lambda org, config: _agent(
            org,
            llm_config=LLMConfig.objects.create(org=org, custom_name="Live main"),
            fallback_llm_config=config,
        ),
        "fallback_llm_config",
    ),
    Link(
        "table-default",
        _llm,
        lambda org, config: _table_url(_table(org, default_llm_config=config)),
        "default_llm_config",
    ),
    Link(
        "table-fallback",
        _llm,
        lambda org, config: _table_url(
            _table(
                org,
                default_llm_config=LLMConfig.objects.create(org=org, custom_name="Live main"),
                fallback_llm_config=config,
            )
        ),
        "fallback_llm_config",
    ),
    Link(
        "table-prompt-llm",
        _llm,
        lambda org, config: _table_with_prompt(org, llm_config=config),
        "llm_config",
        prompt_kind="llm",
    ),
    Link(
        "table-prompt-decision",
        _decision,
        lambda org, config: _table_with_prompt(org, kind="decision", decision_config=config),
        "decision_config",
        prompt_kind="decision",
    ),
    Link("flow-assistant", _llm, _flow_assistant, "llm_config"),
    *(
        Link(
            f"default-{field}",
            make_config,
            lambda org, config, field=field: _default_models(org, **{field: config}),
            field,
            method="put",
        )
        for field, make_config in [
            ("agent_llm_config", _llm),
            ("flow_assistant_llm_config", _llm),
            ("cdt_llm_config", _llm),
            ("embedding_config", _embedding),
        ]
    ),
    Link("decision-linked-llm", _llm, _decision_on_llm, "llm_config"),
    *(
        Link(
            f"voice-{field}",
            _voice(model),
            lambda org, config, field=field: _voice_settings(org, **{field: config}),
            field,
        )
        for field, model in [
            ("openai_config", OpenAIRealtimeConfig),
            ("elevenlabs_config", ElevenLabsRealtimeConfig),
            ("gemini_config", GeminiRealtimeConfig),
        ]
    ),
]

each_link = pytest.mark.parametrize("link", LINKS, ids=lambda link: link.id)


@each_link
def test_a_link_survives_delete_and_restore_and_a_purge_clears_it(
    acme_admin_client, superadmin_in_acme, acme, link
):
    config = link.make_config(acme)
    url = link.make(acme, config)

    _bin(acme_admin_client, config)
    while_binned = link.read(acme_admin_client, url)
    assert _restore(acme_admin_client, config).status_code == 200
    restored = link.read(acme_admin_client, url)
    _bin(acme_admin_client, config)
    purged = superadmin_in_acme.delete(f"/api/{ROUTES[type(config)]}/{config.pk}/purge/")

    assert (while_binned, restored) == (config.pk, config.pk)
    assert purged.status_code == 204, purged.content
    assert link.read(acme_admin_client, url) is None


@each_link
def test_a_binned_link_can_be_saved_again(acme_admin_client, acme, link):
    config = link.make_config(acme)
    url = link.make(acme, config)
    _bin(acme_admin_client, config)

    response = link.save(acme_admin_client, url, config.pk)

    assert response.status_code == 200, response.content
    assert link.read(acme_admin_client, url) == config.pk


@each_link
def test_a_binned_configuration_cannot_be_newly_linked(acme_admin_client, acme, link):
    config = link.make_config(acme)
    url = link.make(acme, None)
    _bin(acme_admin_client, config)
    assert binned_ids(acme_admin_client, ROUTES[type(config)]) == {config.pk}

    response = link.save(acme_admin_client, url, config.pk)

    assert response.status_code == 400, response.content
    assert "Invalid pk" in error_text(response.json())
    assert link.read(acme_admin_client, url) is None


def test_moving_a_binned_llm_from_an_agents_main_to_its_fallback_is_a_new_link(acme_admin_client, acme):
    config = _llm(acme)
    agent = AgentDefinition.objects.create(org=acme, name="writer", llm_config=config)
    live = LLMConfig.objects.create(org=acme, custom_name="Live")
    _bin(acme_admin_client, config)
    assert binned_ids(acme_admin_client, "llm-configs") == {config.pk}

    response = acme_admin_client.patch(
        f"/api/agent-definitions/{agent.pk}/",
        {"llm_config": live.pk, "fallback_llm_config": config.pk},
        format="json",
    )

    assert response.status_code == 400, response.content
    assert "Invalid pk" in error_text(response.json())
    agent.refresh_from_db()
    assert (agent.llm_config_id, agent.fallback_llm_config_id) == (config.pk, None)


# ---- collections ----


@dataclass(frozen=True)
class RagLink:
    """A collection's link to its embedder or LLM."""

    id: str
    rag_type: str
    route: str
    field: str
    make_config: Callable
    not_found: str


RAG_LINKS = [
    RagLink("naive-embedder", "naive", "naive-rag-collection", "embedder", _embedding, "embedder_not_found"),
    RagLink("graph-embedder", "graph", "graph-rag-collection", "embedder", _embedding, "embedder_not_found"),
    RagLink("graph-llm", "graph", "graph-rag-collection", "llm", _llm, "llm_config_not_found"),
]

each_rag_link = pytest.mark.parametrize("link", RAG_LINKS, ids=lambda link: link.id)


def _live_models(org, rag_type: str) -> dict:
    models = {"embedder": EmbeddingConfig.objects.create(org=org, custom_name="Live embedder")}
    if rag_type == "graph":
        models["llm"] = LLMConfig.objects.create(org=org, custom_name="Live LLM")
    return models


def _rag(org, rag_type: str, models: dict) -> SourceCollection:
    collection = SourceCollection.objects.create(org=org, collection_name="Docs")
    base = BaseRagType.objects.create(source_collection=collection, rag_type=rag_type)
    if rag_type == "naive":
        NaiveRag.objects.create(base_rag_type=base, **models)
    else:
        GraphRag.objects.create(
            base_rag_type=base, index_config=GraphRagIndexConfig.objects.create(), **models
        )
    return collection


def _linked_id(client, link: RagLink, collection):
    response = client.get(reverse(link.route, args=[collection.pk]))
    assert response.status_code == 200, response.content
    return response.json()[link.field]


def _save_rag(client, link: RagLink, collection, models: dict):
    body = {f"{field}_id": config.pk for field, config in models.items()}
    return client.post(reverse(link.route, args=[collection.pk]), body, format="json")


@each_rag_link
def test_a_collections_link_survives_delete_and_restore_and_a_purge_clears_it(
    acme_admin_client, superadmin_in_acme, acme, link
):
    config = link.make_config(acme)
    collection = _rag(acme, link.rag_type, {**_live_models(acme, link.rag_type), link.field: config})

    _bin(acme_admin_client, config)
    while_binned = _linked_id(acme_admin_client, link, collection)
    assert _restore(acme_admin_client, config).status_code == 200
    restored = _linked_id(acme_admin_client, link, collection)
    _bin(acme_admin_client, config)
    purged = superadmin_in_acme.delete(f"/api/{ROUTES[type(config)]}/{config.pk}/purge/")

    assert (while_binned, restored) == (config.pk, config.pk)
    assert purged.status_code == 204, purged.content
    assert _linked_id(acme_admin_client, link, collection) is None


@each_rag_link
def test_a_collection_keeps_its_binned_model_but_takes_no_other(acme_admin_client, acme, link):
    linked = link.make_config(acme)
    models = {**_live_models(acme, link.rag_type), link.field: linked}
    collection = _rag(acme, link.rag_type, models)
    other = type(linked).objects.create(org=acme, custom_name="Never linked")
    _bin(acme_admin_client, linked)
    _bin(acme_admin_client, other)

    resaved = _save_rag(acme_admin_client, link, collection, models)
    refused = _save_rag(acme_admin_client, link, collection, {**models, link.field: other})

    assert resaved.status_code < 300, resaved.content
    assert refused.status_code == 400, refused.content
    assert error_codes(refused.json()) == [link.not_found]
    assert _linked_id(acme_admin_client, link, collection) == linked.pk


@each_rag_link
def test_indexing_with_a_binned_model_is_refused_and_nothing_is_queued(
    acme_admin_client, acme, monkeypatch, link
):
    requests = []

    def record_request(client, method, url, **kwargs):
        requests.append((method, str(url)))
        return httpx.Response(202, request=httpx.Request(method, client.base_url.join(url)))

    monkeypatch.setattr(httpx.Client, "request", record_request)
    config = link.make_config(acme)
    collection = _rag(acme, link.rag_type, {**_live_models(acme, link.rag_type), link.field: config})
    document = DocumentMetadata.objects.create(
        source_collection=collection, file_name="guide.txt", file_type="txt", file_size=1
    )
    if link.rag_type == "naive":
        rag = NaiveRag.objects.get(base_rag_type__source_collection=collection)
        item, _ = NaiveRagDocumentConfig.objects.get_or_create(naive_rag=rag, document=document)
    else:
        rag = GraphRag.objects.get(base_rag_type__source_collection=collection)
        item, _ = GraphRagDocument.objects.get_or_create(graph_rag=rag, document=document)
    _bin(acme_admin_client, config)

    response = acme_admin_client.post(
        reverse("process-rag-indexing"),
        {"rag_id": rag.pk, "rag_type": link.rag_type, "document_config_ids": [item.pk]},
        format="json",
    )

    assert response.status_code == 400, response.content
    assert error_codes(response.json()) == ["config_in_recycle_bin"]
    assert "Linked" in error_text(response.json())
    assert requests == []


# ---- copies: a new object, so it links to no binned configuration ----


def _copy(client, route: str, pk: int):
    response = client.post(reverse(route, args=[pk]), {}, format="json")
    assert response.status_code in (200, 201), response.content


@pytest.mark.parametrize(
    ("binned", "copied"),
    [
        # A fallback needs a main model, so a copy that loses its main model has no fallback either.
        ("llm_config", {"llm_config": None, "fallback_llm_config": None}),
        ("fallback_llm_config", {"llm_config": "Live main", "fallback_llm_config": None}),
    ],
)
def test_an_agent_copy_leaves_its_binned_llm_out(acme_admin_client, acme, binned, copied):
    source = AgentDefinition.objects.create(
        org=acme,
        name="writer",
        llm_config=LLMConfig.objects.create(org=acme, custom_name="Live main"),
        fallback_llm_config=LLMConfig.objects.create(org=acme, custom_name="Live fallback"),
    )
    source_links = (source.llm_config_id, source.fallback_llm_config_id)
    _bin(acme_admin_client, getattr(source, binned))

    _copy(acme_admin_client, "agentdefinition-copy", source.pk)

    copy = AgentDefinition.objects.exclude(pk=source.pk).get()
    assert {
        field: config and config.custom_name
        for field, config in [
            ("llm_config", copy.llm_config),
            ("fallback_llm_config", copy.fallback_llm_config),
        ]
    } == copied
    source.refresh_from_db()
    assert (source.llm_config_id, source.fallback_llm_config_id) == source_links


@pytest.mark.parametrize(
    ("field", "model"),
    [
        ("openai_config", OpenAIRealtimeConfig),
        ("elevenlabs_config", ElevenLabsRealtimeConfig),
        ("gemini_config", GeminiRealtimeConfig),
    ],
)
def test_an_agent_copy_keeps_its_voice_settings_without_the_binned_provider(
    acme_admin_client, acme, field, model
):
    config = model.objects.create(org=acme, custom_name="Linked")
    source = AgentDefinition.objects.create(org=acme, name="voice agent")
    RealtimeAgentDefinition.objects.create(
        agent_definition=source, voice="custom-voice", wake_word="Jarvis", **{field: config}
    )
    _bin(acme_admin_client, config)

    _copy(acme_admin_client, "agentdefinition-copy", source.pk)

    copy = RealtimeAgentDefinition.objects.exclude(agent_definition=source).get()
    assert (getattr(copy, field), copy.voice, copy.wake_word) == (None, "custom-voice", "Jarvis")
    original = RealtimeAgentDefinition.objects.get(agent_definition=source)
    assert getattr(original, f"{field}_id") == config.pk


def _table_link_names(node) -> dict:
    """The name of the configuration behind each link of the table and its two prompts."""
    prompts = {prompt.prompt_key: prompt for prompt in node.prompt_configs.all()}
    links = {
        "default": node.default_llm_config,
        "fallback": node.fallback_llm_config,
        "prompt LLM": prompts["ask"].llm_config,
        "prompt decision": prompts["judge"].decision_config,
    }
    return {link: config and config.custom_name for link, config in links.items()}


TABLE_LINKS = ("default", "fallback", "prompt LLM", "prompt decision")


def _fully_linked_table(org) -> tuple[ClassificationDecisionTableNode, dict]:
    """A table with a configuration of its own behind each of `TABLE_LINKS`, and those by link."""
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.create(name="gpt-4o", llm_provider=provider, predefined=True)
    configs = {
        link: LLMConfig.objects.create(org=org, custom_name=link, model=model)
        for link in ("default", "fallback", "prompt LLM")
    }
    configs["prompt decision"] = DecisionConfig.objects.create(
        org=org,
        custom_name="prompt decision",
        provider="typesafe",
        model_name="typesafe/jev-1.14.0",
    )
    node = _table(
        org, default_llm_config=configs["default"], fallback_llm_config=configs["fallback"]
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="ask", llm_config=configs["prompt LLM"]
    )
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node,
        prompt_key="judge",
        kind="decision",
        decision_config=configs["prompt decision"],
    )
    return node, configs


@pytest.mark.parametrize("binned", TABLE_LINKS)
def test_a_flow_copy_leaves_out_only_the_binned_link_of_a_decision_table(acme_admin_client, acme, binned):
    node, configs = _fully_linked_table(acme)
    every_link = {link: link for link in configs}
    _bin(acme_admin_client, configs[binned])

    _copy(acme_admin_client, "graphs-copy", node.graph_id)

    copy = ClassificationDecisionTableNode.objects.exclude(pk=node.pk).get()
    assert _table_link_names(copy) == {**every_link, binned: None}
    original = ClassificationDecisionTableNode.objects.get(pk=node.pk)
    assert _table_link_names(original) == every_link


@pytest.mark.parametrize("binned", TABLE_LINKS)
def test_a_decision_table_pasted_into_another_flow_leaves_out_only_the_binned_link(
    acme_admin_client, acme, binned
):
    node, configs = _fully_linked_table(acme)
    _bin(acme_admin_client, configs[binned])
    exported = GraphPartialExportService(entity_registry).export(
        [NodeRef(entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE, node_id=node.pk)],
        org_id=acme.pk,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not exported.has_errors, exported.errors
    target = Graph.objects.create(org=acme, name="paste target")

    response = acme_admin_client.post(
        f"/api/graphs/{target.pk}/partial-import/",
        {"file": data_to_json_file(data=exported.data, filename="export.json")},
        format="multipart",
    )

    assert response.status_code == 200, response.content
    # A paste answers with the nodes for the editor to save; it writes none itself.
    [pasted] = response.json()["content"]["classification_decision_table_node_list"]
    prompts = {prompt["prompt_key"]: prompt for prompt in pasted["prompt_configs"]}
    assert {
        "default": pasted["default_llm_config"],
        "fallback": pasted["fallback_llm_config"],
        "prompt LLM": prompts["ask"]["llm_config"],
        "prompt decision": prompts["judge"]["decision_config"],
    } == {**{link: config.pk for link, config in configs.items()}, binned: None}
