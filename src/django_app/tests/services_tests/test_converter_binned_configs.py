"""Preparing a flow run that would use a model configuration in the recycle bin.

Every configuration the run needs refuses it with `config_in_recycle_bin`; an agent's fallback
is skipped with a warning (the decision table's is in test_converter_cdt_fallback_llm.py).
"""

import pytest
from agents.models import (
    AgentDefinition,
    Surface,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
)
from ai_models.models import (
    DecisionConfig,
    DefaultModels,
    EmbeddingConfig,
    EmbeddingModel,
    LLMConfig,
    LLMModel,
    Provider,
)
from knowledge.models import BaseRagType, GraphRag, NaiveRag, SourceCollection
from rest_framework.exceptions import APIException
from tables.models import AgentNode, Edge, Graph, StartNode
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    KnowledgeNode,
)
from tables.models.session_models import Session, SessionPrincipal
from tables.services.converter_service import ConverterService
from tables.services.redis_service import RedisService
from tables.services.secrets import secret_service
from tables.services.session_manager_service import SessionManagerService

from tests.knowledge_index import index_graph_rag, index_naive_rag
from tests.rbac_cross_org_fixtures import acme  # noqa: F401

pytestmark = pytest.mark.django_db


def _llm(org, name="Old") -> LLMConfig:
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = LLMModel.objects.get_or_create(name="gpt-4o", llm_provider=provider)[0]
    return LLMConfig.objects.create(custom_name=name, model=model, org=org)


def _embedder(org, name="Old") -> EmbeddingConfig:
    provider = Provider.objects.get_or_create(name="openai")[0]
    model = EmbeddingModel.objects.get_or_create(
        name="text-embedding-3-small", embedding_provider=provider
    )[0]
    return EmbeddingConfig.objects.create(custom_name=name, model=model, org=org)


def _agent_node(flow, **fields) -> AgentNode:
    agent = AgentDefinition.objects.create(org=flow.org, name="writer", **fields)
    return AgentNode.objects.create(graph=flow, node_name="agent", agent_definition=agent)


def _table_node(flow, **fields) -> ClassificationDecisionTableNode:
    return ClassificationDecisionTableNode.objects.create(graph=flow, node_name="cdt", **fields)


def _decision_prompt(node, config) -> None:
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node,
        prompt_key="check",
        kind="decision",
        decision_config=config,
        questions={"is_engineering": {"type": "noul", "instructions": "Engineering?"}},
    )


# Each adds one node to the flow and returns (the node, the configuration its run needs).


def _agent_llm(flow):
    config = _llm(flow.org)
    return _agent_node(flow, llm_config=config), config


def _agent_on_the_default(flow):
    config = _llm(flow.org)
    DefaultModels.objects.create(org=flow.org, agent_llm_config=config)
    return _agent_node(flow, use_default_llm_config=True), config


def _table_default(flow):
    config = _llm(flow.org)
    node = _table_node(flow, default_llm_config=config)
    ClassificationDecisionTablePrompt.objects.create(cdt_node=node, prompt_key="check")
    return node, config


def _table_on_the_default(flow):
    config = _llm(flow.org)
    DefaultModels.objects.create(org=flow.org, cdt_llm_config=config)
    node = _table_node(flow, use_default_llm_config=True)
    ClassificationDecisionTablePrompt.objects.create(cdt_node=node, prompt_key="check")
    return node, config


def _prompt_llm_next_to_a_live_node_default(flow):
    config = _llm(flow.org)
    node = _table_node(flow, default_llm_config=_llm(flow.org, "Live default"))
    ClassificationDecisionTablePrompt.objects.create(
        cdt_node=node, prompt_key="check", llm_config=config
    )
    return node, config


def _decision_config(flow):
    config = DecisionConfig.objects.create(
        org=flow.org,
        custom_name="Old",
        provider="typesafe",
        model_name="typesafe/jev-1.14.0",
        api_key_secret=secret_service.create(text="ts-key", org=flow.org, name="TYPESAFE_KEY"),
    )
    node = _table_node(flow)
    _decision_prompt(node, config)
    return node, config


def _llm_of_a_decision_config(flow):
    config = _llm(flow.org)
    node = _table_node(flow)
    _decision_prompt(
        node,
        DecisionConfig.objects.create(
            org=flow.org, custom_name="Judge", provider="llm", llm_config=config
        ),
    )
    return node, config


def _collection(org, rag_type, **models):
    collection = SourceCollection.objects.create(org=org, collection_name="Docs")
    base = BaseRagType.objects.create(source_collection=collection, rag_type=rag_type)
    if rag_type == "naive":
        rag = NaiveRag.objects.create(base_rag_type=base, rag_status="completed", **models)
        index_naive_rag(rag)
    else:
        rag = GraphRag.objects.create(base_rag_type=base, rag_status="completed", **models)
        index_graph_rag(rag)
    return collection, rag


def _knowledge_node(flow, rag_type, **models) -> KnowledgeNode:
    collection, rag = _collection(flow.org, rag_type, **models)
    return KnowledgeNode.objects.create(
        graph=flow,
        node_name="search",
        source_collection=collection,
        rag_type=rag_type,
        rag_id=rag.pk,
        query="q",
    )


def _embedder_of_a_searched_collection(flow):
    config = _embedder(flow.org)
    return _knowledge_node(flow, "naive", embedder=config), config


def _llm_of_a_searched_collection(flow):
    config = _llm(flow.org)
    return _knowledge_node(flow, "graph", embedder=_embedder(flow.org, "Live"), llm=config), config


def _embedder_of_a_collection_an_agent_searches(flow):
    config = _embedder(flow.org)
    collection, _ = _collection(flow.org, "naive", embedder=config)
    surface = Surface.objects.create(org=flow.org, name="Docs surface")
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
    node = _agent_node(flow, llm_config=_llm(flow.org, "Live"))
    node.surface_list.set([surface])
    return node, config


@pytest.fixture
def flow(acme):  # noqa: F811
    flow = Graph.objects.create(name="flow", org=acme)
    StartNode.objects.create(graph=flow, variables={})
    return flow


def _prepare_run(flow, node):
    start = StartNode.objects.get(graph=flow)
    Edge.objects.create(graph=flow, start_node_id=start.pk, end_node_id=node.pk)
    session = Session.objects.create(
        graph=flow, status=Session.SessionStatus.PENDING, variables={}
    )
    SessionPrincipal.objects.create(session=session, kind=SessionPrincipal.ActionKind.TRIGGER)
    return SessionManagerService(
        redis_service=RedisService(), converter_service=ConverterService()
    ).create_session_data(session=session, start_node=start)


@pytest.mark.parametrize(
    ("add_node", "kind"),
    [
        (_agent_llm, "LLM"),
        (_agent_on_the_default, "LLM"),
        (_table_default, "LLM"),
        (_table_on_the_default, "LLM"),
        (_prompt_llm_next_to_a_live_node_default, "LLM"),
        (_decision_config, "Decision model"),
        (_llm_of_a_decision_config, "LLM"),
        (_embedder_of_a_searched_collection, "Embedding"),
        (_llm_of_a_searched_collection, "LLM"),
        (_embedder_of_a_collection_an_agent_searches, "Embedding"),
    ],
    ids=lambda value: value.__name__.strip("_") if callable(value) else "",
)
def test_a_run_that_needs_a_binned_configuration_is_refused(flow, add_node, kind):
    node, config = add_node(flow)
    config.delete()

    with pytest.raises(APIException) as refusal:
        _prepare_run(flow, node)

    assert (refusal.value.status_code, refusal.value.get_codes()) == (400, "config_in_recycle_bin")
    assert str(refusal.value.detail) == (
        f"{kind} config 'Old' is in the recycle bin. Restore it from the Recycle Bin or choose "
        "another one, and try again."
    )


def test_an_agents_binned_fallback_is_skipped_with_a_warning_that_names_it(flow):
    fallback = _llm(flow.org, "Backup")
    node = _agent_node(flow, llm_config=_llm(flow.org, "Main"), fallback_llm_config=fallback)
    fallback.delete()

    data = _prepare_run(flow, node)

    [agent_node] = data.graph.agent_node_list
    agent = agent_node.agent_definition
    assert agent.fallback_llm is None
    assert agent.fallback_llm_warning == (
        'Fallback LLM config "Backup" is in the recycle bin and was skipped.'
    )
    assert agent.llm.config.custom_name == "Main"
