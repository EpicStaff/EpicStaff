"""OutdatedKnowledgeWarningService: the knowledge warnings a started session carries.

A node searching a collection whose RAG it cannot search, searches in an earlier index, or
searches while it is outdated gets one session warning per RAG. Which RAG a run searches is
pinned by the payload tests (test_task_node_payload.py); these pin the warning each gets.

Application layer: the service runs against the real test DB; only the run_session tail
(SessionData build + Redis publish) is stubbed in the session-start tests.
"""

from __future__ import annotations

import pytest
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
from tests.knowledge_index import index_graph_rag, index_naive_rag
from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401

OUTDATED = "outdated"
COMPLETED = "completed"
FAILED = "failed"
DELETED_DOCUMENT_REASON = {"indexed_document_deleted": "Indexed document was deleted."}

OUTDATED_WARNING = "knowledge_rag_outdated"
NOT_SEARCHED_WARNING = "knowledge_rag_not_searched"
PREVIOUS_INDEX_WARNING = "knowledge_rag_searched_with_previous_index"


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


def _naive_rag(
    collection, *, rag_status, embedder=None, outdated_reasons=None, indexed=False
) -> NaiveRag:
    """A naive RAG; `indexed` gives it the stored embeddings a run searches."""
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
    )
    rag = NaiveRag.objects.create(
        base_rag_type=rag_type,
        rag_status=rag_status,
        embedder=embedder,
        outdated_reasons=outdated_reasons or {},
    )
    if indexed:
        index_naive_rag(rag)
    return rag


def _graph_rag(
    collection, *, rag_status, embedder=None, outdated_reasons=None, indexed=False
) -> GraphRag:
    """A graph RAG; `indexed` gives it the finished index (`processed_at`) a run searches."""
    rag_type = BaseRagType.objects.create(
        source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
    )
    rag = GraphRag.objects.create(
        base_rag_type=rag_type,
        rag_status=rag_status,
        embedder=embedder,
        outdated_reasons=outdated_reasons or {},
    )
    if indexed:
        index_graph_rag(rag)
    return rag


_RAG_BUILDERS = {"naive": _naive_rag, "graph": _graph_rag}


def _attach_naive_search(surface, collection) -> None:
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)


def _attach_search(surface, collection, rag_type: str) -> None:
    knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
    if rag_type == "naive":
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
    else:
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge)


def _outdated_warning(*, node, flow, flow_name, collection, rag_type, rag, outdated_reasons) -> dict:
    """The warning for `node` searching the outdated `rag`, without its human-readable `reason`."""
    return {
        "type": OUTDATED_WARNING,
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
    }


def _rag_status_warning(warning_type, *, node, flow, collection, rag_type, rag) -> dict:
    """A not-searched or previous-index warning for `node` and `rag`, without its `reason`."""
    return {
        "type": warning_type,
        "node_id": node.pk,
        "node_name": node.node_name,
        "node_type": type(node).__name__,
        "flow_id": flow.pk,
        "flow_name": flow.name,
        "collection_id": collection.pk,
        "collection_name": collection.collection_name,
        "rag_type": rag_type,
        "rag_id": rag.pk,
        "rag_status": rag.rag_status,
    }


def _without_reason(warnings: list[dict]) -> list[dict]:
    """The warnings minus their `reason` sentence: its wording is not the contract, the fields are."""
    assert all(warning["reason"] for warning in warnings)
    return [{key: value for key, value in warning.items() if key != "reason"} for warning in warnings]


def _build_warnings(graph, subflow_ids=()) -> list[dict]:
    """Run the service on the surfaces run_session loads for it: the flow's and its subflows'."""
    node_surfaces = NodeSurfaceService.load_combined_surfaces([graph.pk, *subflow_ids])
    return OutdatedKnowledgeWarningService().build_warnings(graph, subflow_ids, node_surfaces)


# (rag status, has a usable index, warning type or None, what the reason says, if pinned).
# The not-searched reason names why by status; the brief pins those texts.
_NAIVE_CASES = [
    ("completed", True, None, None),
    ("partial", True, None, None),
    ("outdated", True, OUTDATED_WARNING, None),
    ("processing", True, PREVIOUS_INDEX_WARNING, None),
    ("failed", True, PREVIOUS_INDEX_WARNING, None),
    ("cancelled", True, PREVIOUS_INDEX_WARNING, None),
    ("new", False, NOT_SEARCHED_WARNING, "it has no indexed documents"),
    ("processing", False, NOT_SEARCHED_WARNING, "it is being indexed"),
    ("failed", False, NOT_SEARCHED_WARNING, "its indexing failed"),
    ("cancelled", False, NOT_SEARCHED_WARNING, "its indexing was cancelled"),
    ("outdated", False, NOT_SEARCHED_WARNING, "it has no index to search"),
    # Its status says completed, but it has nothing to search.
    ("completed", False, NOT_SEARCHED_WARNING, "it has no index to search"),
]
_GRAPH_CASES = [
    ("completed", True, None, None),
    ("outdated", True, OUTDATED_WARNING, None),
    ("failed", True, PREVIOUS_INDEX_WARNING, None),
    ("cancelled", True, PREVIOUS_INDEX_WARNING, None),
    # A graph being re-indexed still serves the earlier index from its live slot while the
    # rebuild writes into the other slot: the run searches it with the previous index.
    ("processing", True, PREVIOUS_INDEX_WARNING, None),
    # A graph marked NEW keeps its earlier `processed_at` and index (NEW means every
    # indexed document was removed, not that the stored graph was cleared): the run
    # searches the earlier index and there is nothing new to warn about.
    ("new", True, None, None),
    ("processing", False, NOT_SEARCHED_WARNING, "it is being indexed"),
    ("failed", False, NOT_SEARCHED_WARNING, "its indexing failed"),
    ("cancelled", False, NOT_SEARCHED_WARNING, "its indexing was cancelled"),
    ("outdated", False, NOT_SEARCHED_WARNING, "it has no index to search"),
    ("completed", False, NOT_SEARCHED_WARNING, "it has no index to search"),
]
_SURFACE_CASES = [
    pytest.param(
        rag_type,
        *case,
        id=f"{rag_type}-{case[0]}-{'indexed' if case[1] else 'unindexed'}",
    )
    for rag_type, cases in (("naive", _NAIVE_CASES), ("graph", _GRAPH_CASES))
    for case in cases
]


@pytest.mark.django_db
class TestOutdatedKnowledgeWarningService:
    @pytest.mark.parametrize(
        ("rag_type", "rag_status", "indexed", "expected_type", "reason_says"), _SURFACE_CASES
    )
    def test_surface_collection_gets_one_warning_chosen_by_its_index_and_status(
        self,
        graph,
        task_node,
        surface,
        collection,
        embedding_config,
        rag_type,
        rag_status,
        indexed,
        expected_type,
        reason_says,
    ):
        rag = _RAG_BUILDERS[rag_type](
            collection,
            rag_status=rag_status,
            embedder=embedding_config,
            outdated_reasons=DELETED_DOCUMENT_REASON if rag_status == OUTDATED else None,
            indexed=indexed,
        )
        _attach_search(surface, collection, rag_type)
        task_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        if expected_type is None:
            assert warnings == []
        elif expected_type == OUTDATED_WARNING:
            assert _without_reason(warnings) == [
                _outdated_warning(
                    node=task_node,
                    flow=graph,
                    flow_name="Support flow",
                    collection=collection,
                    rag_type=rag_type,
                    rag=rag,
                    outdated_reasons=DELETED_DOCUMENT_REASON,
                )
            ]
        else:
            assert _without_reason(warnings) == [
                _rag_status_warning(
                    expected_type,
                    node=task_node,
                    flow=graph,
                    collection=collection,
                    rag_type=rag_type,
                    rag=rag,
                )
            ]
        if reason_says is not None:
            assert reason_says in warnings[0]["reason"]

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
            indexed=True,
        )
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _without_reason(_build_warnings(graph)) == [
            _outdated_warning(
                node=task_node,
                flow=graph,
                flow_name="Support flow",
                collection=collection,
                rag_type="naive",
                rag=rag,
                outdated_reasons={
                    "indexed_document_deleted": "Indexed document was deleted.",
                    "changed_embedding_config": "Embedding config was changed.",
                },
            )
        ]

    def test_agent_node_inline_graph_search_on_an_outdated_graph_rag_is_warned(
        self, graph, agent_node, collection, embedding_config
    ):
        rag = _graph_rag(
            collection,
            rag_status=OUTDATED,
            embedder=embedding_config,
            outdated_reasons=DELETED_DOCUMENT_REASON,
            indexed=True,
        )
        inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)
        knowledge = AgentInlineSurfaceKnowledge.objects.create(
            agent_inline_surface=inline_surface, collection=collection
        )
        AgentInlineSurfaceGraphLocalSearchConfig.objects.create(surface_knowledge=knowledge)

        assert _without_reason(_build_warnings(graph)) == [
            _outdated_warning(
                node=agent_node,
                flow=graph,
                flow_name="Support flow",
                collection=collection,
                rag_type="graph",
                rag=rag,
                outdated_reasons=DELETED_DOCUMENT_REASON,
            )
        ]

    def test_knowledge_node_naming_an_outdated_rag_is_warned_without_reasons_when_none_recorded(
        self, graph, collection
    ):
        # Without an index: a knowledge node searches the RAG it names, whatever its index.
        rag = _graph_rag(collection, rag_status=OUTDATED)
        knowledge_node = KnowledgeNode.objects.create(
            graph=graph,
            node_name="Look up policy",
            source_collection=collection,
            rag_type="graph",
            rag_id=rag.graph_rag_id,
        )

        assert _without_reason(_build_warnings(graph)) == [
            _outdated_warning(
                node=knowledge_node,
                flow=graph,
                flow_name="Support flow",
                collection=collection,
                rag_type="graph",
                rag=rag,
                outdated_reasons={},
            )
        ]

    @pytest.mark.parametrize("rag_type", ["naive", "graph"])
    @pytest.mark.parametrize("rag_status", ["new", "processing", FAILED, "cancelled"])
    def test_knowledge_node_gets_only_the_outdated_warning(
        self, graph, collection, rag_type, rag_status
    ):
        rag = _RAG_BUILDERS[rag_type](collection, rag_status=rag_status)
        KnowledgeNode.objects.create(
            graph=graph,
            node_name="Look up policy",
            source_collection=collection,
            rag_type=rag_type,
            rag_id=rag.pk,
        )

        assert _build_warnings(graph) == []

    def test_run_is_warned_about_the_rag_it_searches_not_the_collections_unindexed_one(
        self, graph, task_node, surface, collection, embedding_config
    ):
        searched = _naive_rag(
            collection, rag_status=OUTDATED, embedder=embedding_config, indexed=True
        )
        _naive_rag(collection, rag_status=COMPLETED, embedder=embedding_config)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _without_reason(_build_warnings(graph)) == [
            _outdated_warning(
                node=task_node,
                flow=graph,
                flow_name="Support flow",
                collection=collection,
                rag_type="naive",
                rag=searched,
                outdated_reasons={},
            )
        ]

    def test_outdated_graph_rag_is_not_warned_when_the_surface_only_searches_naive(
        self, graph, task_node, surface, collection, embedding_config
    ):
        _naive_rag(collection, rag_status=COMPLETED, embedder=embedding_config, indexed=True)
        _graph_rag(collection, rag_status=OUTDATED, embedder=embedding_config, indexed=True)
        _attach_naive_search(surface, collection)
        task_node.surface_list.set([surface])

        assert _build_warnings(graph) == []

    def test_outdated_rag_without_embedder_is_not_warned_as_the_run_skips_it(
        self, graph, task_node, surface, collection
    ):
        _naive_rag(collection, rag_status=OUTDATED, indexed=True)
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

    @pytest.mark.parametrize(
        ("rag_status", "indexed"), [(OUTDATED, True), (FAILED, True), (FAILED, False)]
    )
    def test_one_collection_reached_through_two_surfaces_of_one_node_is_warned_once(
        self, acme, graph, task_node, surface, collection, embedding_config, rag_status, indexed
    ):
        _naive_rag(collection, rag_status=rag_status, embedder=embedding_config, indexed=indexed)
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

    def test_each_node_and_each_rag_it_searches_is_warned_separately(
        self, graph, task_node, agent_node, surface, collection, embedding_config
    ):
        naive_rag = _naive_rag(collection, rag_status=FAILED, embedder=embedding_config)
        graph_rag = _graph_rag(
            collection, rag_status=OUTDATED, embedder=embedding_config, indexed=True
        )
        knowledge = SurfaceKnowledge.objects.create(surface=surface, collection=collection)
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
        SurfaceGraphBasicSearchConfig.objects.create(surface_knowledge=knowledge)
        task_node.surface_list.set([surface])
        agent_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        assert sorted(
            (warning["node_id"], warning["type"], warning["rag_id"]) for warning in warnings
        ) == sorted(
            [
                (task_node.pk, OUTDATED_WARNING, graph_rag.pk),
                (agent_node.pk, OUTDATED_WARNING, graph_rag.pk),
                (task_node.pk, NOT_SEARCHED_WARNING, naive_rag.pk),
                (agent_node.pk, NOT_SEARCHED_WARNING, naive_rag.pk),
            ]
        )

    @pytest.mark.parametrize(
        ("rag_status", "indexed", "expected_type"),
        [
            (OUTDATED, True, OUTDATED_WARNING),
            (FAILED, True, PREVIOUS_INDEX_WARNING),
            (FAILED, False, NOT_SEARCHED_WARNING),
        ],
    )
    def test_collection_of_another_organization_is_named_by_its_id(
        self, beta, graph, task_node, surface, embedding_config, rag_status, indexed, expected_type
    ):
        beta_collection = SourceCollection.objects.create(org=beta, collection_name="Beta secrets")
        _naive_rag(beta_collection, rag_status=rag_status, embedder=embedding_config, indexed=indexed)
        _attach_naive_search(surface, beta_collection)
        task_node.surface_list.set([surface])

        (warning,) = _build_warnings(graph)

        assert warning["type"] == expected_type
        assert warning["collection_id"] == beta_collection.pk
        assert warning["collection_name"] is None
        assert f"'#{beta_collection.pk}'" in warning["reason"]
        assert "Beta secrets" not in warning["reason"]

    def test_node_of_a_subflow_binned_after_its_surfaces_were_loaded_is_warned_with_the_flow_id(
        self, acme, graph, surface, collection, embedding_config
    ):
        subflow = Graph.objects.create(name="Lookup subflow", org=acme)
        rag = _naive_rag(collection, rag_status=OUTDATED, embedder=embedding_config, indexed=True)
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

        assert _without_reason(warnings) == [
            _outdated_warning(
                node=subflow_task_node,
                flow=subflow,
                flow_name=None,
                collection=collection,
                rag_type="naive",
                rag=rag,
                outdated_reasons={},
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
    mocker, acme, graph, collection, django_capture_on_commit_callbacks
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

    with django_capture_on_commit_callbacks(execute=True):
        session_id = session_manager.run_session(
            graph_id=graph.pk, variables={}, user=None, trigger=TriggerSpec.manual()
        )

    assert _without_reason(SessionWarningMessage.objects.get(session_id=session_id).messages) == [
        _outdated_warning(
            node=knowledge_node,
            flow=subflow,
            flow_name="Lookup subflow",
            collection=collection,
            rag_type="naive",
            rag=rag,
            outdated_reasons={"indexed_document_deleted": "Indexed document was deleted."},
        )
    ]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("indexed", "expected_type"),
    [(False, NOT_SEARCHED_WARNING), (True, PREVIOUS_INDEX_WARNING)],
)
def test_run_session_stores_the_rag_status_warning_of_a_surface_collection(
    mocker,
    acme,
    graph,
    task_node,
    surface,
    collection,
    embedding_config,
    django_capture_on_commit_callbacks,
    indexed,
    expected_type,
):
    rag = _naive_rag(collection, rag_status=FAILED, embedder=embedding_config, indexed=indexed)
    _attach_naive_search(surface, collection)
    task_node.surface_list.set([surface])
    session_manager = _session_manager_reaching_subflows(mocker, acme, [])

    with django_capture_on_commit_callbacks(execute=True):
        session_id = session_manager.run_session(
            graph_id=graph.pk, variables={}, user=None, trigger=TriggerSpec.manual()
        )

    assert _without_reason(SessionWarningMessage.objects.get(session_id=session_id).messages) == [
        _rag_status_warning(
            expected_type,
            node=task_node,
            flow=graph,
            collection=collection,
            rag_type="naive",
            rag=rag,
        )
    ]
