"""A model whose provider this server does not have is left out of an import with the
configs on it; the rest of the file imports, and what used a left-out config has none."""

import pytest
from agents.models import AgentDefinition
from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel, Provider
from django.test import override_settings
from rbac.access.effective import EffectivePermissions
from rbac.models.enums import Permission, ResourceType

from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.import_export.services.import_service import ImportService
from tables.import_export.services.inspect_service import InspectService
from tables.import_export.services.partial_export_service import (
    GraphPartialExportService,
    NodeRef,
)
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import AgentNode, Graph
from tables.models.graph_models import ClassificationDecisionTableNode
from tests.helpers import UNRESTRICTED_EXPORT_POLICY
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

MISSING_PROVIDER = "provider-of-another-server"
EMBEDDING_ENTRIES = {
    EntityType.EMBEDDING_MODEL: [
        {
            "id": 801,
            "name": "lost-embedder",
            "provider_name": MISSING_PROVIDER,
            "is_custom": True,
            "predefined": False,
            "tags": [],
        },
        {
            "id": 802,
            "name": "text-embedding-3-small",
            "provider_name": "openai",
            "is_custom": True,
            "predefined": False,
            "tags": [],
        },
    ],
    EntityType.EMBEDDING_CONFIG: [
        {"id": 811, "custom_name": "lost embedding config", "model": 801},
        {"id": 812, "custom_name": "kept embedding config", "model": 802},
    ],
}
VOICE_ENTRIES = {
    EntityType.OPENAI_REALTIME_CONFIG: [
        {"id": 901, "custom_name": "Front desk voice", "model_name": "gpt-realtime-1.5"}
    ]
}


def _llm_config(org, provider_name, name) -> LLMConfig:
    model = LLMModel.objects.create(
        name=f"{name}-model",
        llm_provider=Provider.objects.get_or_create(name=provider_name)[0],
        is_custom=True,
        org=org,
    )
    return LLMConfig.objects.create(custom_name=name, model=model, org=org)


@pytest.fixture
def source_flow(beta):
    """A flow of another org whose agent and classifier each use a lost and a kept config."""
    lost = _llm_config(beta, MISSING_PROVIDER, "lost")
    kept = _llm_config(beta, "openai", "kept")
    graph = Graph.objects.create(name="Source", org=beta)
    agent = AgentDefinition.objects.create(
        org=beta, name="Clerk", llm_config=lost, fallback_llm_config=kept
    )
    AgentNode.objects.create(graph=graph, node_name="Agent", agent_definition=agent)
    ClassificationDecisionTableNode.objects.create(
        graph=graph, node_name="Classifier", default_llm_config=lost, fallback_llm_config=kept
    )
    return graph


def _import_full(graph, org) -> tuple[list[dict], dict]:
    data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )
    _remove_provider()

    id_mapper, _ = ImportService(entity_registry).import_data(
        {**data, **EMBEDDING_ENTRIES, **VOICE_ENTRIES}, EntityType.GRAPH, org_id=org.id
    )

    classifier = ClassificationDecisionTableNode.objects.get(graph__org=org)
    return id_mapper.skipped, {
        "default": classifier.default_llm_config_id,
        "fallback": classifier.fallback_llm_config_id,
    }


def _import_partial(graph, org) -> tuple[list[dict], dict]:
    result = GraphPartialExportService(entity_registry).export(
        [
            NodeRef(entity_type=EntityType.AGENT_NODE, node_id=graph.agent_node_list.get().id),
            NodeRef(
                entity_type=EntityType.CLASSIFICATION_DECISION_TABLE_NODE,
                node_id=graph.classification_decision_table_node_list.get().id,
            ),
        ],
        org_id=graph.org_id,
        policy=UNRESTRICTED_EXPORT_POLICY,
    )
    assert not result.has_errors, result.errors
    _remove_provider()

    imported = PartialImportService(entity_registry).import_data(
        {**result.data, **EMBEDDING_ENTRIES, **VOICE_ENTRIES},
        Graph.objects.create(name="Target", org=org),
        org_id=org.id,
    )

    [classifier] = imported.content["classification_decision_table_node_list"]
    return imported.id_mapper.skipped, {
        "default": classifier["default_llm_config"],
        "fallback": classifier["fallback_llm_config"],
    }


def _remove_provider() -> None:
    # Renamed, not deleted: a delete would take the source organization's rows with it.
    Provider.objects.filter(name=MISSING_PROVIDER).update(name="renamed-provider")


@pytest.mark.parametrize("import_file", [_import_full, _import_partial], ids=["full", "partial"])
def test_configs_of_a_missing_provider_are_left_out_and_the_rest_is_imported(
    acme, source_flow, import_file
):
    lost = LLMConfig.objects.get(custom_name="lost")

    with override_settings(REALTIME_ENABLED=False):
        skipped, classifier = import_file(source_flow, acme)

    kept = LLMConfig.objects.get(org=acme)
    assert (kept.custom_name, kept.model.name) == ("kept", "kept-model")
    assert LLMModel.objects.get(org=acme) == kept.model
    kept_embedding = EmbeddingConfig.objects.get(org=acme)
    assert kept_embedding.custom_name == "kept embedding config"
    assert EmbeddingModel.objects.get(org=acme) == kept_embedding.model

    # An agent without a primary model keeps no fallback either.
    agent = AgentDefinition.objects.get(org=acme)
    assert (agent.llm_config_id, agent.fallback_llm_config_id) == (None, None)
    assert classifier == {"default": None, "fallback": kept.id}

    unavailable = {"reason": "provider_unavailable", "provider_name": MISSING_PROVIDER}
    assert sorted(skipped, key=lambda entry: entry["entity_type"]) == [
        {"entity_type": "EmbeddingConfig", "entity_id": 811, "name": "lost embedding config", **unavailable},
        {"entity_type": "EmbeddingModel", "entity_id": 801, "name": "lost-embedder", **unavailable},
        {"entity_type": "LLMConfig", "entity_id": lost.id, "name": "lost", **unavailable},
        {"entity_type": "LLMModel", "entity_id": lost.model_id, "name": "lost-model", **unavailable},
        # Left out for another reason: no provider_name.
        {"entity_type": "OpenAIRealtimeConfig", "entity_id": 901, "name": "Front desk voice", "reason": "disabled"},
    ]


def _llm_config_file(*provider_fields: dict) -> dict:
    """A file with one LLM config per given model `provider_name` part, each with an endpoint."""
    return {
        EntityType.LLM_MODEL: [
            {"id": index, "name": f"model-{index}", "is_custom": True, "predefined": False, "tags": [], **fields}
            for index, fields in enumerate(provider_fields, start=1)
        ],
        EntityType.LLM_CONFIG: [
            {
                "id": 10 + index,
                "custom_name": f"config-{index}",
                "model": index,
                "parameters": {},
                "connection": {"base_url": "https://gateway.example"},
                "tags": [],
            }
            for index, _ in enumerate(provider_fields, start=1)
        ],
    }


@pytest.mark.parametrize(
    "provider_fields, reported_name",
    [
        ({}, None),
        ({"provider_name": None}, None),
        ({"provider_name": 7}, "7"),
        ({"provider_name": ["openai"]}, "['openai']"),
    ],
    ids=["missing", "null", "number", "list"],
)
def test_a_model_that_names_no_provider_is_left_out_with_its_config(
    acme, provider_fields, reported_name
):
    Provider.objects.get_or_create(name="openai")
    file = _llm_config_file(provider_fields, {"provider_name": "openai"})

    id_mapper, _ = ImportService(entity_registry).import_data(
        file, EntityType.LLM_CONFIG, org_id=acme.id
    )

    assert LLMConfig.objects.get(org=acme).custom_name == "config-2"
    unavailable = {"reason": "provider_unavailable", "provider_name": reported_name}
    assert id_mapper.skipped == [
        {"entity_type": "LLMModel", "entity_id": 1, "name": "model-1", **unavailable},
        {"entity_type": "LLMConfig", "entity_id": 11, "name": "config-1", **unavailable},
    ]


def test_a_left_out_config_needs_no_permission_to_create_llm_configs(acme, beta):
    graph = Graph.objects.create(name="Source", org=beta)
    ClassificationDecisionTableNode.objects.create(
        graph=graph,
        node_name="Classifier",
        default_llm_config=_llm_config(beta, MISSING_PROVIDER, "lost"),
    )
    data = (
        ExportService(entity_registry)
        .export_entities(EntityType.GRAPH, [graph.id], policy=UNRESTRICTED_EXPORT_POLICY)
        .data
    )
    _remove_provider()
    flows_only = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={ResourceType.FLOWS: int(Permission.CREATE | Permission.READ)},
    )

    ImportService(entity_registry).import_data(
        data, EntityType.GRAPH, org_id=acme.id, effective_permissions=flows_only
    )

    assert Graph.objects.filter(org=acme).count() == 1
    assert not LLMConfig.objects.filter(org=acme).exists()


def test_the_import_review_keeps_file_positions_when_a_provider_is_missing(acme):
    Provider.objects.get_or_create(name="openai")
    file = _llm_config_file({"provider_name": MISSING_PROVIDER}, {"provider_name": "openai"})

    items = InspectService().inspect(file, org_id=acme.id)["review_items"]

    # The dialog matches its rows to the file by position.
    assert {item["name"]: item["file_index"] for item in items}["config-2"] == 1
