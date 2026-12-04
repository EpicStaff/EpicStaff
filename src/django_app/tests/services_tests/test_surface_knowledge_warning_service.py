"""Tests for SurfaceKnowledgeWarningService.

Covers:
- TaskNode/AgentNode surfaces whose knowledge collection has no search
  config set (naive/graph_basic/graph_local all None) -- the case
  BaseNodePayloadService._build_collection_spec silently drops.
- Inline surfaces are covered too, not just catalog surface_list.
- run_session persists the combined persistent-variable + surface warnings
  into a single SessionWarningMessage row.
"""

from __future__ import annotations

import pytest
from src.shared.models import GraphData, SessionData

from agents.models import Surface
from agents.services.node_surface_service import NodeSurfaceService
from agents.models.surface_models import (
    AgentInlineSurface,
    AgentInlineSurfaceKnowledge,
    SurfaceKnowledge,
    SurfaceNaiveSearchConfig,
)
from storage_credentials.services.session_credential_service import (
    SessionStorageCredentials,
    session_credential_service,
)
from tables.models.graph_models import AgentNode, Graph, TaskNode
from tables.models.knowledge_models.collection_models import SourceCollection
from tables.models.session_models import SessionWarningMessage
from tables.services.persistent_variables_service import RunVariablesResult
from tables.services.session_manager_service import SessionManagerService
from tables.services.surface_knowledge_warning_service import (
    SurfaceKnowledgeWarningService,
)
from tables.services.trigger_spec import TriggerSpec


@pytest.fixture
def graph(default_org):
    return Graph.objects.create(name="surface-knowledge-warning-graph", org=default_org)


@pytest.fixture
def surface(default_org):
    return Surface.objects.create(
        org=default_org,
        name="surface-knowledge-warning-surface",
        instructions="",
    )


@pytest.fixture
def collection(default_org):
    return SourceCollection.objects.create(
        org=default_org, collection_name="surface-knowledge-warning-collection"
    )


@pytest.fixture
def task_node(graph):
    return TaskNode.objects.create(graph=graph, node_name="warning-task-node")


@pytest.fixture
def agent_node(graph):
    return AgentNode.objects.create(graph=graph, node_name="warning-agent-node")


def _empty_session_data() -> SessionData:
    """Real session data with an empty graph: only the session's own records are under
    test, and a hand-made stand-in breaks as soon as production reads a new field."""
    return SessionData(id=1, org_id=1, audit_retention_days=0, graph=GraphData(name="stub", entrypoint="__end__", end_node=None))


def _stub_publish(mocker) -> SessionManagerService:
    """Stub the run_session tail (SessionData build + Redis publish) so tests
    don't need a fully wired, runnable graph.

    Patches the singleton instances, not their classes: an earlier test that undid a
    `monkeypatch.setattr(instance, ...)` left the original bound method in the instance's
    `__dict__`, where it shadows any class patch. `mocker` removes these instance
    attributes again when the test ends.
    """
    session_manager = SessionManagerService()
    mocker.patch.object(
        session_manager,
        "create_session_data",
        lambda session, **kwargs: _empty_session_data(),
    )
    mocker.patch.object(
        session_manager.redis_service,
        "publish_session_data",
        lambda session_data, **kwargs: 2,
    )
    mocker.patch.object(
        session_credential_service,
        "issue_session_accounts",
        lambda **kwargs: SessionStorageCredentials(),
    )
    return session_manager


def _build_warnings(graph: Graph, flow_ids: list[int] | None = None) -> list[dict]:
    """Run the service on the surfaces of `flow_ids` (the flow itself by default), loaded
    the way run_session loads them."""
    node_surfaces = NodeSurfaceService.load_combined_surfaces(flow_ids or [graph.pk])
    return SurfaceKnowledgeWarningService().build_warnings(graph, node_surfaces)


@pytest.mark.django_db
class TestSurfaceKnowledgeWarningService:
    def test_task_node_surface_without_search_config_warns_once(
        self, graph, task_node, surface, collection
    ):
        SurfaceKnowledge.objects.create(surface=surface, collection=collection)
        task_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        assert warnings == [
            {
                "type": "knowledge_collection_without_search_config",
                "node_id": task_node.pk,
                "node_name": "warning-task-node",
                "node_type": "TaskNode",
                "collection_id": collection.pk,
                "collection_name": "surface-knowledge-warning-collection",
                "reason": (
                    "Knowledge collection 'surface-knowledge-warning-collection', used by "
                    "'warning-task-node', has no search configuration set "
                    "and will not be available to the agent."
                ),
            }
        ]

    def test_task_node_surface_with_naive_search_config_has_no_warning(
        self, graph, task_node, surface, collection
    ):
        knowledge = SurfaceKnowledge.objects.create(
            surface=surface, collection=collection
        )
        SurfaceNaiveSearchConfig.objects.create(surface_knowledge=knowledge)
        task_node.surface_list.set([surface])

        warnings = _build_warnings(graph)

        assert warnings == []

    def test_agent_node_inline_surface_without_search_config_warns(
        self, graph, agent_node, collection
    ):
        inline_surface = AgentInlineSurface.objects.create(agent_node=agent_node)

        AgentInlineSurfaceKnowledge.objects.create(
            agent_inline_surface=inline_surface, collection=collection
        )

        warnings = _build_warnings(graph)

        assert warnings == [
            {
                "type": "knowledge_collection_without_search_config",
                "node_id": agent_node.pk,
                "node_name": "warning-agent-node",
                "node_type": "AgentNode",
                "collection_id": collection.pk,
                "collection_name": "surface-knowledge-warning-collection",
                "reason": (
                    "Knowledge collection 'surface-knowledge-warning-collection', used by "
                    "'warning-agent-node', has no search configuration set "
                    "and will not be available to the agent."
                ),
            }
        ]

    def test_node_of_a_subflow_is_not_checked(self, default_org, graph, surface, collection):
        subflow = Graph.objects.create(name="surface-knowledge-warning-subflow", org=default_org)
        subflow_task_node = TaskNode.objects.create(graph=subflow, node_name="subflow-task-node")
        SurfaceKnowledge.objects.create(surface=surface, collection=collection)
        subflow_task_node.surface_list.set([surface])

        warnings = _build_warnings(graph, [graph.pk, subflow.pk])

        assert warnings == []

    def test_graph_with_nodes_but_no_surfaces_has_no_warnings(
        self, graph, task_node, agent_node
    ):
        warnings = _build_warnings(graph)

        assert warnings == []


@pytest.mark.django_db
class TestSessionWarningPersistence:
    def test_run_session_persists_persistent_variable_and_surface_warnings_together(
        self, default_org, graph, task_node, surface, collection, mocker
    ):
        SurfaceKnowledge.objects.create(surface=surface, collection=collection)
        task_node.surface_list.set([surface])

        sm = _stub_publish(mocker)
        mocker.patch.object(
            sm.persistent_variables_service,
            "build_run_variables",
            lambda graph, user, payload, allow_persistent_override=False: RunVariablesResult(
                variables=payload or {},
                graph_user=None,
                warnings=["A persistent variable warning."],
            ),
        )

        session_id = sm.run_session(
            graph_id=graph.id,
            variables={},
            user=None,
            trigger=TriggerSpec.manual(),
        )

        warning_row = SessionWarningMessage.objects.get(session_id=session_id)
        assert warning_row.messages == [
            "A persistent variable warning.",
            {
                "type": "knowledge_collection_without_search_config",
                "node_id": task_node.pk,
                "node_name": "warning-task-node",
                "node_type": "TaskNode",
                "collection_id": collection.pk,
                "collection_name": "surface-knowledge-warning-collection",
                "reason": (
                    "Knowledge collection 'surface-knowledge-warning-collection', used by "
                    "'warning-task-node', has no search configuration set "
                    "and will not be available to the agent."
                ),
            },
        ]
