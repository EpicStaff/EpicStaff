"""OutdatedKnowledgeWarningService: a run that searches an outdated RAG gets a session warning.

Application layer: the service runs against the real test DB; only the run_session tail
(SessionData build + Redis publish) is stubbed in the session-start test.
"""

from __future__ import annotations

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from src.shared.models import GraphData, SessionData, SubGraphData

from agents.models import Surface
from agents.models.surface_models import (
    AgentInlineSurface,
    AgentInlineSurfaceGraphLocalSearchConfig,
    AgentInlineSurfaceKnowledge,
    InlineSurface,
    InlineSurfaceKnowledge,
    InlineSurfaceNaiveSearchConfig,
    SurfaceGraphBasicSearchConfig,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
)
from agents.services.node_surface_service import NodeSurfaceService
from storage_credentials.services.session_credential_service import (
    SessionStorageCredentials,
    session_credential_service,
)
from tables.models.graph_models import AgentNode, Graph, KnowledgeNode, TaskNode
from tables.models.knowledge_models.collection_models import BaseRagType, SourceCollection
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.models.session_models import SessionWarningMessage
from tables.services.outdated_knowledge_warning_service import (
    OutdatedKnowledgeWarningService,
)
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from tests.fixtures import embedding_config, embedding_model, openai_provider  # noqa: F401
from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401

OUTDATED = "outdated"
COMPLETED = "completed"
DELETED_DOCUMENT_REASON = {"indexed_document_deleted": "Indexed document was deleted."}


@pytest.fixture
def graph(acme):
    return Graph.objects.create(name="Support flow", org=acme)


@pytest.fixture
def collection(acme):
    return SourceCollection.objects.create(org=acme, collection_name="Handbook")


@pytest.fixture
def surface(acme):
    return Surface.objects.create(org=acme, name="Handbook access", instructions="")


@pytest.fixture
def task_node(graph):
    return TaskNode.objects.create(graph=graph, node_name="Answer question")


@pytest.fixture
def agent_node(graph):
    return AgentNode.objects.create(graph=graph, node_name="Researcher")


def _naive_rag(collection, *, rag_status, embedder=None, outdated_reasons=None) -> NaiveRag:
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )
    return NaiveRag.objects.create(
        base_rag_type=rag_type,
        rag_status=rag_status,
        embedder=embedder,
        outdated_reasons=outdated_reasons or {},
    )


def _graph_rag(collection, *, rag_status, embedder=None, outdated_reasons=None) -> GraphRag:
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    return GraphRag.objects.create(
        base_rag_type=rag_type,
        rag_status=rag_status,
        embedder=embedder,
        outdated_reasons=outdated_reasons or {},
    )


def _attach_naive_search(surface, collection) -> None:
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)


def _outdated_warning(
    *, node, flow, flow_name, collection, rag_type, rag, outdated_reasons, reason
) -> dict:
    """The warning for `node` searching the outdated `rag`, from the values the test gives."""
    return {
        "type": "knowledge_rag_outdated",
        "node_id": node.pk,
        "node_name": node.node_name,
        "node_type": type(node).__name__,
        "flow_id": flow.pk,
        "flow_name": flow_name,
        "collection_id": collection.pk,
        "collection_name": collection.collection_name,
        "rag_type": rag_type,
        "rag_id": rag.pk,
        "outdated_reasons": outdated_reasons,
        "reason": reason,
    }


def _build_warnings(graph, subflow_ids=()) -> list[dict]:
    """Run the service on the surfaces run_session loads for it: the flow's and its subflows'."""
    node_surfaces = NodeSurfaceService.load_combined_surfaces([graph.pk, *subflow_ids])
    return OutdatedKnowledgeWarningService().build_warnings(graph, subflow_ids, node_surfaces)


@pytest.mark.django_db
class TestOutdatedKnowledgeWarningService:
    def test_task_node_searching_an_outdated_naive_rag_is_warned_with_its_reasons(
        self, graph, task_node, surface, collection, embedding_config
    ):
        rag = _naive_rag(
            collection,
            rag_status=OUTDATED,
            embedder=embedding_config,
            outdated_reasons={
                "indexed_document_deleted": "Indexed document was deleted.",
                "changed_embedding_config": "Embedding config was changed.",
            },
        )
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        assert warnings == [
            {
                "type": "knowledge_rag_outdated",
                "node_id": task_node.pk,
                "node_name": "Answer question",
                "node_type": "TaskNode",
                "flow_id": graph.pk,
                "flow_name": "Support flow",
                "collection_id": collection.pk,
                "collection_name": "Handbook",
                "rag_type": "naive",
                "rag_id": rag.naive_rag_id,
                "outdated_reasons": {
                    "indexed_document_deleted": "Indexed document was deleted.",
                    "changed_embedding_config": "Embedding config was changed.",
                },
                "reason": (
                    "The Naive RAG of knowledge collection 'Handbook', used by 'Answer "
                    "question', is outdated (Embedding config was changed; Indexed document "
                    "was deleted). Re-index it so that searches use the current documents."
                ),
            }
        ]

    def test_agent_node_inline_graph_search_on_an_outdated_graph_rag_is_warned(
        self, graph, agent_node, collection, embedding_config
    ):
        rag = _graph_rag(
            collection,
            rag_status=OUTDATED,
            embedder=embedding_config,
            outdated_reasons=DELETED_DOCUMENT_REASON,
        )
        inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)
        knowledge = AgentInlineSurfaceKnowledge.objects.create(
            agent_inline_surface=inline_surface, collection=collection
        )
        AgentInlineSurfaceGraphLocalSearchConfig.objects.create(surface_knowledge=knowledge)

        warnings = _build_warnings(graph)

        assert warnings == [
            {
                "type": "knowledge_rag_outdated",
                "node_id": agent_node.pk,
                "node_name": "Researcher",
                "node_type": "AgentNode",
                "flow_id": graph.pk,
                "flow_name": "Support flow",
                "collection_id": collection.pk,
                "collection_name": "Handbook",
                "rag_type": "graph",
                "rag_id": rag.graph_rag_id,
                "outdated_reasons": {"indexed_document_deleted": "Indexed document was deleted."},
                "reason": (
                    "The Graph RAG of knowledge collection 'Handbook', used by 'Researcher', "
                    "is outdated (Indexed document was deleted). "
                    "Re-index it so that searches use the current documents."
                ),
            }
        ]

    def test_knowledge_node_naming_an_outdated_rag_is_warned_without_reasons_when_none_recorded(
        self, graph, collection
    ):
        rag = _graph_rag(collection, rag_status=OUTDATED)
        knowledge_node = KnowledgeNode.objects.create(
            graph=graph,
            node_name="Look up policy",
            source_collection=collection,
            rag_type="graph",
            rag_id=rag.graph_rag_id,
        )

        warnings = _build_warnings(graph)

        assert warnings == [
            {
                "type": "knowledge_rag_outdated",
                "node_id": knowledge_node.pk,
                "node_name": "Look up policy",
                "node_type": "KnowledgeNode",
                "flow_id": graph.pk,
                "flow_name": "Support flow",
                "collection_id": collection.pk,
                "collection_name": "Handbook",
                "rag_type": "graph",
                "rag_id": rag.graph_rag_id,
                "outdated_reasons": {},
                "reason": (
                    "The Graph RAG of knowledge collection 'Handbook', used by 'Look up "
                    "policy', is outdated. Re-index it so that searches use the current "
                    "documents."
                ),
            }
        ]

    @pytest.mark.parametrize(
        "rag_status", ["new", "processing", COMPLETED, "failed", "cancelled", "partial"]
    )
    def test_rag_that_is_not_outdated_is_not_warned(
        self, graph, task_node, surface, collection, embedding_config, rag_status
    ):
        _naive_rag(collection, rag_status=rag_status, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _build_warnings(graph) == []

    def test_outdated_rag_is_not_warned_when_the_run_searches_a_completed_one_of_the_collection(
        self, graph, task_node, surface, collection, embedding_config
    ):
        _naive_rag(collection, rag_status=COMPLETED, embedder=embedding_config)
        _naive_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _build_warnings(graph) == []

    @pytest.mark.parametrize(
        ("older_status", "newer_status", "expected_warning_count"),
        [(OUTDATED, "failed", 0), ("failed", OUTDATED, 1)],
    )
    def test_without_a_completed_rag_the_run_searches_the_newest_one(
        self,
        graph,
        task_node,
        surface,
        collection,
        embedding_config,
        older_status,
        newer_status,
        expected_warning_count,
    ):
        _naive_rag(collection, rag_status=older_status, embedder=embedding_config)
        _naive_rag(collection, rag_status=newer_status, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert len(_build_warnings(graph)) == expected_warning_count

    def test_outdated_graph_rag_is_not_warned_when_the_surface_only_searches_naive(
        self, graph, task_node, surface, collection, embedding_config
    ):
        _naive_rag(collection, rag_status=COMPLETED, embedder=embedding_config)
        _graph_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _build_warnings(graph) == []

    def test_outdated_rag_without_embedder_is_not_warned_as_the_run_skips_it(
        self, graph, task_node, surface, collection
    ):
        _naive_rag(collection, rag_status=OUTDATED)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _build_warnings(graph) == []

    def test_knowledge_node_whose_rag_is_not_in_its_collection_is_not_warned(
        self, acme, graph, collection
    ):
        other_collection = SourceCollection.objects.create(org=acme, collection_name="Other")
        foreign_rag = _naive_rag(other_collection, rag_status=OUTDATED)
        KnowledgeNode.objects.create(
            graph=graph,
            source_collection=collection,
            rag_type="naive",
            rag_id=foreign_rag.naive_rag_id,
        )

        assert _build_warnings(graph) == []

    def test_one_collection_reached_through_two_surfaces_of_one_node_is_warned_once(
        self, acme, graph, task_node, surface, collection, embedding_config
    ):
        _naive_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        second_surface = Surface.objects.create(org=acme, name="Second", instructions="")
        _attach_naive_search(surface, collection)
        _attach_naive_search(second_surface, collection)
        inline_surface = InlineSurface.objects.create(task_node=task_node)
        inline_knowledge = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface, collection=collection
        )
        InlineSurfaceNaiveSearchConfig.objects.create(surface_knowledge=inline_knowledge)
        task_node.surface_list.set([surface, second_surface])

        warnings = _build_warnings(graph)

        assert len(warnings) == 1

    def test_each_node_and_each_outdated_rag_it_searches_is_warned_separately(
        self, graph, task_node, agent_node, surface, collection, embedding_config
    ):
        naive_rag = _naive_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        graph_rag = _graph_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge)
        task_node.surface_list.set([surface])
        agent_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        def by_reason(warning):
            return warning["reason"]

        assert sorted(warnings, key=by_reason) == [
            _outdated_warning(
                node=node,
                flow=graph,
                flow_name="Support flow",
                collection=collection,
                rag_type=rag_type,
                rag=rag,
                outdated_reasons={},
                reason=reason,
            )
            for node, rag_type, rag, reason in [
                (
                    task_node,
                    "graph",
                    graph_rag,
                    "The Graph RAG of knowledge collection 'Handbook', used by 'Answer "
                    "question', is outdated. Re-index it so that searches use the current "
                    "documents.",
                ),
                (
                    agent_node,
                    "graph",
                    graph_rag,
                    "The Graph RAG of knowledge collection 'Handbook', used by 'Researcher', "
                    "is outdated. Re-index it so that searches use the current documents.",
                ),
                (
                    task_node,
                    "naive",
                    naive_rag,
                    "The Naive RAG of knowledge collection 'Handbook', used by 'Answer "
                    "question', is outdated. Re-index it so that searches use the current "
                    "documents.",
                ),
                (
                    agent_node,
                    "naive",
                    naive_rag,
                    "The Naive RAG of knowledge collection 'Handbook', used by 'Researcher', "
                    "is outdated. Re-index it so that searches use the current documents.",
                ),
            ]
        ]

    def test_subflow_node_is_warned_with_its_flow_name(self, acme, graph, collection):
        subflow = Graph.objects.create(name="Lookup subflow", org=acme)
        rag = _naive_rag(collection, rag_status=OUTDATED)
        knowledge_node = KnowledgeNode.objects.create(
            graph=subflow,
            node_name="Look up policy",
            source_collection=collection,
            rag_type="naive",
            rag_id=rag.naive_rag_id,
        )

        warnings = _build_warnings(graph, [subflow.pk])

        assert warnings == [
            _outdated_warning(
                node=knowledge_node,
                flow=subflow,
                flow_name="Lookup subflow",
                collection=collection,
                rag_type="naive",
                rag=rag,
                outdated_reasons={},
                reason=(
                    "The Naive RAG of knowledge collection 'Handbook', used by 'Look up "
                    "policy' in flow 'Lookup subflow', is outdated. "
                    "Re-index it so that searches use the current documents."
                ),
            )
        ]

    def test_node_of_a_subflow_binned_after_its_surfaces_were_loaded_is_warned_with_the_flow_id(
        self, acme, graph, surface, collection, embedding_config
    ):
        subflow = Graph.objects.create(name="Lookup subflow", org=acme)
        rag = _naive_rag(collection, rag_status=OUTDATED, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        subflow_task_node = TaskNode.objects.create(graph=subflow, node_name="Answer question")
        subflow_task_node.surface_list.set([surface])
        node_surfaces = NodeSurfaceService.load_combined_surfaces([graph.pk, subflow.pk])
        # Binned between the surface load and the flow name lookup, the way a concurrent
        # delete lands: the flow's name is no longer found.
        subflow.delete()

        warnings = OutdatedKnowledgeWarningService().build_warnings(
            graph, [subflow.pk], node_surfaces
        )

        assert warnings == [
            _outdated_warning(
                node=subflow_task_node,
                flow=subflow,
                flow_name=None,
                collection=collection,
                rag_type="naive",
                rag=rag,
                outdated_reasons={},
                reason=(
                    "The Naive RAG of knowledge collection 'Handbook', used by 'Answer "
                    f"question' in flow '#{subflow.pk}', is outdated. "
                    "Re-index it so that searches use the current documents."
                ),
            )
        ]

    def test_another_organizations_flow_using_an_outdated_rag_is_not_reported(
        self, graph, beta
    ):
        beta_graph = Graph.objects.create(name="Beta flow", org=beta)
        beta_collection = SourceCollection.objects.create(org=beta, collection_name="Beta docs")
        rag = _naive_rag(beta_collection, rag_status=OUTDATED)
        KnowledgeNode.objects.create(
            graph=beta_graph,
            node_name="Beta lookup",
            source_collection=beta_collection,
            rag_type="naive",
            rag_id=rag.naive_rag_id,
        )

        assert _build_warnings(graph) == []


def _session_manager_reaching_subflows(mocker, org, subflow_ids) -> SessionManagerService:
    """A session manager whose run reaches `subflow_ids` and publishes nowhere.

    The subflow ids come from the session data the run built; the real build needs a fully
    wired, runnable flow, so it is replaced by one that reaches the subflows.

    Patches the singleton instances, not their classes: an earlier test that undid a
    `monkeypatch.setattr(instance, ...)` left the original bound method in the instance's
    `__dict__`, where it shadows any class patch. `mocker` removes these instance
    attributes again when the test ends.
    """
    session_manager = SessionManagerService()
    mocker.patch.object(
        session_manager,
        "create_session_data",
        lambda session, **kwargs: SessionData(
            id=session.pk,
            org_id=org.pk,
            audit_retention_days=0,
            graph=GraphData(name="stub", entrypoint="__end__", end_node=None),
            unique_subgraph_list=[
                SubGraphData(
                    id=subflow_id,
                    data=GraphData(name="stub", entrypoint="__end__", end_node=None),
                )
                for subflow_id in subflow_ids
            ],
        ),
    )
    mocker.patch.object(
        session_manager.redis_service, "publish_session_data", lambda session_data, **kwargs: 1
    )
    mocker.patch.object(
        session_credential_service,
        "issue_session_accounts",
        lambda **kwargs: SessionStorageCredentials(),
    )
    return session_manager


@pytest.mark.django_db
def test_run_session_stores_the_outdated_knowledge_warning_of_a_subflow(
    mocker, acme, graph, collection
):
    subflow = Graph.objects.create(name="Lookup subflow", org=acme)
    rag = _naive_rag(collection, rag_status=OUTDATED, outdated_reasons=DELETED_DOCUMENT_REASON)
    knowledge_node = KnowledgeNode.objects.create(
        graph=subflow,
        node_name="Look up policy",
        source_collection=collection,
        rag_type="naive",
        rag_id=rag.naive_rag_id,
    )
    session_manager = _session_manager_reaching_subflows(mocker, acme, [subflow.pk])

    session_id = session_manager.run_session(
        graph_id=graph.pk, variables={}, user=None, trigger=TriggerSpec.manual()
    )

    assert SessionWarningMessage.objects.get(session_id=session_id).messages == [
        _outdated_warning(
            node=knowledge_node,
            flow=subflow,
            flow_name="Lookup subflow",
            collection=collection,
            rag_type="naive",
            rag=rag,
            outdated_reasons={"indexed_document_deleted": "Indexed document was deleted."},
            reason=(
                "The Naive RAG of knowledge collection 'Handbook', used by 'Look up policy' "
                "in flow 'Lookup subflow', is outdated (Indexed document was deleted). "
                "Re-index it so that searches use the current documents."
            ),
        )
    ]


def _flow_with_nodes_searching_knowledge(
    org, embedder, node_count: int, flow_name: str
) -> tuple[Graph, Graph]:
    """A flow and its subflow with `node_count` task, agent and knowledge nodes each.

    Every node has its own collection and surfaces, so a query per node, per surface or
    per collection shows up in the query count.
    """
    graph = Graph.objects.create(name=flow_name, org=org)
    subflow = Graph.objects.create(name=f"{flow_name} subflow", org=org)
    for index in range(node_count):
        for flow in (graph, subflow):
            collection = SourceCollection.objects.create(
                org=org, collection_name=f"{flow.name} collection {index}"
            )
            naive_rag = _naive_rag(collection, rag_status=OUTDATED, embedder=embedder)
            _graph_rag(collection, rag_status=OUTDATED, embedder=embedder)
            unconfigured_collection = SourceCollection.objects.create(
                org=org, collection_name=f"{flow.name} unconfigured {index}"
            )

            surface = Surface.objects.create(
                org=org, name=f"{flow.name} surface {index}", instructions=""
            )
            knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
            SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
            SurfaceKnowledge.objects.create(surface=surface, collection=unconfigured_collection)

            task_node = TaskNode.objects.create(graph=flow, node_name=f"Task {index}")
            task_node.surface_list.set([surface])
            inline_surface = InlineSurface.objects.create(task_node=task_node)
            inline_knowledge = InlineSurfaceKnowledge.objects.create(
                inline_surface=inline_surface, collection=collection
            )
            InlineSurfaceNaiveSearchConfig.objects.create(surface_knowledge=inline_knowledge)

            agent_node = AgentNode.objects.create(graph=flow, node_name=f"Agent {index}")
            agent_inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)
            agent_knowledge = AgentInlineSurfaceKnowledge.objects.create(
                agent_inline_surface=agent_inline_surface, collection=collection
            )
            AgentInlineSurfaceGraphLocalSearchConfig.objects.create(
                surface_knowledge=agent_knowledge
            )

            KnowledgeNode.objects.create(
                graph=flow,
                node_name=f"Lookup {index}",
                source_collection=collection,
                rag_type="naive",
                rag_id=naive_rag.naive_rag_id,
            )
    return graph, subflow


def _run_and_count_queries(mocker, org, graph, subflow) -> tuple[int, list[dict]]:
    """Run the flow; return how many queries the run issued, and its stored warnings."""
    session_manager = _session_manager_reaching_subflows(mocker, org, [subflow.pk])
    with CaptureQueriesContext(connection) as captured:
        session_id = session_manager.run_session(
            graph_id=graph.pk, variables={}, user=None, trigger=TriggerSpec.manual()
        )
    return len(captured), SessionWarningMessage.objects.get(session_id=session_id).messages


@pytest.mark.django_db
def test_run_session_warning_queries_do_not_grow_with_the_number_of_nodes(
    mocker, acme, embedding_config
):
    # Warms the per-process caches a first run fills, so both measured runs start alike.
    _run_and_count_queries(
        mocker,
        acme,
        *_flow_with_nodes_searching_knowledge(acme, embedding_config, 1, "Warm-up"),
    )

    one_node_query_count, one_node_warnings = _run_and_count_queries(
        mocker,
        acme,
        *_flow_with_nodes_searching_knowledge(acme, embedding_config, 1, "One node"),
    )
    three_node_query_count, three_node_warnings = _run_and_count_queries(
        mocker,
        acme,
        *_flow_with_nodes_searching_knowledge(acme, embedding_config, 3, "Three nodes"),
    )

    # Per index: an outdated warning for the task, agent and knowledge node of the flow and
    # of the subflow, and a surface warning for the flow's unconfigured collection (subflow
    # nodes are not checked for that).
    assert len(one_node_warnings) == 1 * 7
    assert len(three_node_warnings) == 3 * 7
    assert three_node_query_count == one_node_query_count
