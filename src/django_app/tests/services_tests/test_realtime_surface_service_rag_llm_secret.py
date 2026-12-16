"""Realtime graph-RAG knowledge search never threaded an LLM API key through
to knowledge_new — only the embedder key was resolved. GraphSearchOrchestrator
unconditionally sets the completion model's `api_key` from whatever
`llm_api_key` it receives, so a naive-RAG-shaped resolution (embedder only)
made every graph RAG search through realtime fail with
`litellm.exceptions.InternalServerError: Missing credentials`.

These tests pin down that `RealtimeSurfaceService.resolve` resolves a graph
RAG's LLM secret id too, and leaves it `None` for naive RAG (no LLM call to key).
"""

import pytest

from agents.models import AgentDefinition, Surface
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import (
    SurfaceGraphBasicSearchConfig,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
)

from ai_models.models import EmbeddingConfig, EmbeddingModel, LLMConfig, LLMModel
from tables.models.knowledge_models.collection_models import (
    BaseRagType,
    SourceCollection,
)
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from rbac.models import Organization
from tables.services.converter_service import ConverterService
from realtime.services.realtime_surface_service import RealtimeSurfaceService
from tables.services.secrets import secret_service
from tests.knowledge_index import index_graph_rag, index_naive_rag


@pytest.fixture
def org(db):
    return Organization.objects.create(name="RealtimeSurfaceRagLlmSecret Org")


@pytest.fixture
def collection(db, org):
    return SourceCollection.objects.create(
        collection_name="RealtimeSurfaceRagLlmSecret Collection",
        org=org,
    )


def _resolve_for_realtime(org, collection, rag_type):
    """Give a realtime agent a surface searching `collection`, then resolve it."""
    agent = AgentDefinition.objects.create(
        org=org, name="rag-secret-agent", instruction_list=[{"name": "Instruction_1.md", "content": "x"}]
    )
    surface = Surface.objects.create(org=org, name="rag-secret-surface", instructions="")
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    if rag_type == "naive":
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge, search_limit=5, similarity_threshold="0.5")
    else:
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge, prompt="basic prompt", k=7)
    AgentDefaultSurface.objects.create(agent_definition=agent, surface=surface, place=SurfacePlace.REALTIME)
    return RealtimeSurfaceService(converter_service=ConverterService()).resolve(agent)


def _embedder(*, org, secret=None):
    model = EmbeddingModel.objects.create(name="embedder-model", org=org)
    return EmbeddingConfig.objects.create(
        custom_name="embedder-cfg", model=model, api_key_secret=secret, org=org
    )


def _llm_config(*, org, secret=None):
    model = LLMModel.objects.create(name="llm-model", org=org)
    return LLMConfig.objects.create(
        custom_name="llm-cfg", model=model, api_key_secret=secret, org=org
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("rag_kind", "with_llm"),
    [("graph", True), ("graph", False), ("naive", False)],
    ids=["graph-with-llm", "graph-without-llm", "naive-has-no-llm"],
)
def test_resolve_reports_the_rag_embedder_and_llm_secret_ids(org, collection, rag_kind, with_llm):
    embedder_secret = secret_service.create(text="sk-emb", org=org, name="emb")
    embedder = _embedder(org=org, secret=embedder_secret)
    llm_secret = secret_service.create(text="sk-llm", org=org, name="llm") if with_llm else None
    if rag_kind == "graph":
        base_rag = BaseRagType.objects.create(source_collection=collection, rag_type=BaseRagType.RagType.GRAPH)
        index_graph_rag(
            GraphRag.objects.create(
                base_rag_type=base_rag,
                embedder=embedder,
                llm=_llm_config(org=org, secret=llm_secret) if with_llm else None,
                rag_status=GraphRag.GraphRagStatus.COMPLETED,
            )
        )
    else:
        base_rag = BaseRagType.objects.create(source_collection=collection, rag_type=BaseRagType.RagType.NAIVE)
        index_naive_rag(
            NaiveRag.objects.create(
                base_rag_type=base_rag, embedder=embedder, rag_status=NaiveRag.NaiveRagStatus.COMPLETED
            )
        )

    result = _resolve_for_realtime(org, collection, rag_kind)

    assert result.rag_type_id.startswith(f"{rag_kind}:")
    assert result.rag_embedder_api_key_secret_id == embedder_secret.pk
    assert result.rag_llm_api_key_secret_id == (llm_secret.pk if with_llm else None)
