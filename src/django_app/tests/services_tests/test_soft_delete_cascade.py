"""Tests for the generic, introspection-based soft-delete cascade mechanism
(`tables.services.soft_delete.DeleteService`) and the `SoftDeleteFields` /
`SoftDeleteMixin` base classes it operates on.

Covers, per root and per mechanism rule:
- Full cascade through a multi-level subtree on `delete()` (always soft).
- `purge()` removes a root and its whole subtree, binned rows included.
- A model with only `SoftDeleteFields` (no `SoftDeleteMixin`) always hard-deletes
  on a direct `.delete()`.
- `Session.graph` is a kept link: the session follows its binned flow untouched.
- Forward-FK targets (`PythonCode`, `DocumentContent`, `GraphRagIndexConfig`)
  are never visited by the reverse-relation walker.
- `ScheduleTriggerNode.is_active` (business field) is untouched by the cascade,
  distinct from `active` (soft-delete field) on the same model.
- The PROTECT/RESTRICT/DO_NOTHING guards in `_DeleteContext._process_related_object`.
"""

import json
import uuid
from unittest.mock import MagicMock

import pytest
from django.apps import apps
from django.db import connection, models
from django.db.models.deletion import ProtectedError, RestrictedError
from django.core.exceptions import ImproperlyConfigured
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from agents.models import (
    AgentInlineSurface,
    AgentInlineSurfaceGraphDriftSearchConfig,
    AgentInlineSurfaceGraphGlobalSearchConfig,
    AgentInlineSurfaceKnowledge,
    InlineSurface,
    InlineSurfaceGraphDriftSearchConfig,
    InlineSurfaceGraphGlobalSearchConfig,
    InlineSurfaceKnowledge,
    InlineSurfacePythonTool,
    Surface,
    SurfacePythonTool,
    ToolMode,
)
from django_app.settings import SCHEDULE_CHANNEL
from tables.models import (
    BaseRagType,
    DocumentContent,
    DocumentMetadata,
    Graph,
    GraphNote,
    GraphOrganizationUser,
    GraphSessionMessage,
    GraphVersion,
    KnowledgeNode,
    PythonCode,
    PythonNode,
    ScheduleTriggerNode,
    Session,
    SourceCollection,
    TaskNode,
    WebhookTriggerNode,
)
from tables.models import Agent, AgentNode, AgentNodeTask, Edge, SubGraphNode
from tables.models.favorite_models import PythonCodeToolFavorite
from tables.models.knowledge_models.graphrag_models import (
    KnowledgeNodeGraphRagBasicSearchConfig,
    KnowledgeNodeGraphRagDriftSearchConfig,
    KnowledgeNodeGraphRagGlobalSearchConfig,
    KnowledgeNodeGraphRagLocalSearchConfig,
)
from tables.models.knowledge_models.naive_rag_models import (
    AgentNaiveRag,
    KnowledgeNodeNaiveRagSearchConfig,
    NaiveRag,
)
from tables.models.label_models import Label
from tables.import_export.serializers.knowledge_node import (
    _GraphBasicSearchConfigImportSerializer,
    _GraphDriftSearchConfigImportSerializer,
    _GraphGlobalSearchConfigImportSerializer,
    _GraphLocalSearchConfigImportSerializer,
    _NaiveSearchConfigImportSerializer,
)
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES, SoftDeleteFields, copied_field_values
from tables.serializers.model_serializers.realtime_serializers import RealtimeAgentDefinitionSerializer
from tables.import_export.enums import EntityType
from tables.import_export.id_mapper import IDMapper
from tables.import_export.strategies.nodes.knowledge_node import KnowledgeNodeStrategy
from tables.services.copy_services.node_copy_handlers import copy_knowledge_node
from tables.services.machine_file_access.copying import _FileAccessCopy
from tables.models.session_models import SessionTrigger
from rbac.models import OrganizationUser
from tables.models.webhook_models import (
    WebhookTrigger,
    WebhookTriggerAuth,
    WebhookTriggerAuthKind,
)
from tables.models.knowledge_models.graphrag_models import (
    GraphRag,
    GraphRagDocument,
    GraphRagIndexConfig,
)
from tables.services.soft_delete import DeleteService, _DeleteContext
from agents.models import AgentDefinition
from tables.exceptions import CrossOrgCascadeError
from tables.models import Crew, CrewNode
from tables.services import cascade_org_guard
from tables.services.cascade_org_guard import CascadeOrgGuard, org_paths
from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401  -- fixtures
from tests.knowledge_content import stored_document_content


@pytest.mark.django_db
class TestFullCascadePerRoot:
    """Item 1: soft-deleting each root cascades through its full subtree."""

    def test_graph_cascades_through_task_node_inline_surface_knowledge(
        self, graph, default_org
    ):
        task_node = TaskNode.objects.create(graph=graph, node_name="task_1")
        inline_surface = InlineSurface.objects.create(task_node=task_node)
        # The knowledge collection is a forward-FK target of InlineSurfaceKnowledge,
        # not a descendant of `graph` — it must stay untouched by this cascade.
        attached_collection = SourceCollection.objects.create(
            org=default_org, collection_name="Attached KB"
        )
        inline_surface_knowledge = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface, collection=attached_collection
        )

        graph.delete()

        graph.refresh_from_db()
        task_node.refresh_from_db()
        inline_surface.refresh_from_db()
        inline_surface_knowledge.refresh_from_db()
        attached_collection.refresh_from_db()

        for obj in (graph, task_node, inline_surface, inline_surface_knowledge):
            assert obj.active is False
            assert obj.soft_deleted_at is not None

        assert attached_collection.active is True
        assert attached_collection.soft_deleted_at is None

    def test_source_collection_cascades_through_document_and_graph_rag(
        self, default_org
    ):
        collection = SourceCollection.objects.create(
            org=default_org, collection_name="Docs KB"
        )
        document_content = stored_document_content(b"payload")
        document = DocumentMetadata.objects.create(
            source_collection=collection,
            document_content=document_content,
            file_name="report.txt",
            file_type=DocumentMetadata.DocumentFileType.TXT,
            file_size=7,
        )
        base_rag_type = BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
        )
        graph_rag = GraphRag.objects.create(base_rag_type=base_rag_type)
        graph_rag_document = GraphRagDocument.objects.create(
            graph_rag=graph_rag, document=document
        )

        collection.delete()

        collection.refresh_from_db()
        document.refresh_from_db()
        base_rag_type.refresh_from_db()
        graph_rag.refresh_from_db()
        graph_rag_document.refresh_from_db()

        for obj in (collection, document, base_rag_type, graph_rag, graph_rag_document):
            assert obj.active is False
            assert obj.soft_deleted_at is not None

        # DocumentContent is a forward-FK target of DocumentMetadata — never visited.
        document_content.refresh_from_db()
        assert not isinstance(document_content, SoftDeleteFields)

    def test_python_code_tool_cascades_through_config(
        self, python_code_tool, python_code_tool_config
    ):
        python_code_tool.delete()

        python_code_tool.refresh_from_db()
        python_code_tool_config.refresh_from_db()

        assert python_code_tool.active is False
        assert python_code_tool.soft_deleted_at is not None
        assert python_code_tool_config.active is False
        assert python_code_tool_config.soft_deleted_at is not None

    def test_graph_cascades_through_knowledge_node(self, graph):
        """KnowledgeNode previously lacked
        SoftDeleteFields entirely, so its sole reverse-CASCADE handling
        fell through to `_hard_delete` — a graph soft-delete would
        permanently destroy its KnowledgeNode children while every other
        node type on the graph survived as a soft-deleted row. KnowledgeNode
        now carries SoftDeleteFields like the other node types, so it must
        soft-delete and remain queryable via `all_objects`."""
        knowledge_node = KnowledgeNode.objects.create(graph=graph)

        graph.delete()

        knowledge_node.refresh_from_db()
        assert knowledge_node.active is False
        assert knowledge_node.soft_deleted_at is not None
        assert KnowledgeNode.all_objects.filter(pk=knowledge_node.pk).exists()

    def test_graph_version_soft_deletes(self, graph):
        """GraphVersion has no reverse-relation descendants of its own — the
        cascade mechanism still needs to soft-delete the root object itself."""
        version = GraphVersion.objects.create(
            graph=graph, name="v1", snapshot={}, dependencies={}
        )

        version.delete()

        version.refresh_from_db()
        assert version.active is False
        assert version.soft_deleted_at is not None


@pytest.mark.django_db
class TestPurgePath:
    """`delete()` on a root always moves it to the recycle bin; `purge()` removes
    it for good through Django's Collector, binned subtree rows included."""

    def test_delete_is_soft_without_any_setting(self, graph):
        task_node = TaskNode.objects.create(graph=graph, node_name="task_1")

        graph.delete()

        assert Graph.deleted_objects.filter(id=graph.id).exists()
        assert TaskNode.deleted_objects.filter(id=task_node.id).exists()

    def test_purge_removes_binned_subtree_but_not_forward_fk_targets(self, graph, default_org):
        task_node = TaskNode.objects.create(graph=graph, node_name="task_1")
        inline_surface = InlineSurface.objects.create(task_node=task_node)
        attached_collection = SourceCollection.objects.create(
            org=default_org, collection_name="Attached KB"
        )
        inline_surface_knowledge = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface, collection=attached_collection
        )
        graph.delete()

        Graph.all_objects.get(id=graph.id).purge()

        assert not Graph.all_objects.filter(id=graph.id).exists()
        assert not TaskNode.all_objects.filter(id=task_node.id).exists()
        assert not InlineSurface.all_objects.filter(id=inline_surface.id).exists()
        assert not InlineSurfaceKnowledge.all_objects.filter(id=inline_surface_knowledge.id).exists()
        # Forward-FK target: the Collector never reaches it.
        assert SourceCollection.all_objects.filter(
            collection_id=attached_collection.collection_id
        ).exists()


@pytest.mark.django_db
class TestDirectDeleteOnGroup2OnlyModel:
    """Item 3: a model with only `SoftDeleteFields` (no `SoftDeleteMixin`)
    always performs a normal hard delete on a direct `.delete()` call, because
    it never overrides `delete()`."""

    def test_direct_delete_on_task_node_is_always_hard_delete(self, graph):
        task_node = TaskNode.objects.create(graph=graph, node_name="standalone_task")
        task_node_id = task_node.id

        task_node.delete()

        assert not TaskNode.all_objects.filter(id=task_node_id).exists()


@pytest.mark.django_db
class TestSessionKeepsItsBinnedFlow:
    """`Session.graph` and `Session.graph_user` (and `SessionTrigger.triggered_by_user`)
    are kept links: binning the flow, and with it its GraphOrganizationUser rows,
    writes nothing to its sessions, so a restore brings them back as they were."""

    @staticmethod
    def _session_with_message(graph, organization_user):
        graph_user = GraphOrganizationUser.objects.get_or_create(
            graph=graph, organization_user=organization_user
        )[0]
        session = Session.objects.create(
            graph=graph, graph_user=graph_user, status=Session.SessionStatus.RUN
        )
        SessionTrigger.objects.create(
            session=session,
            trigger_type=SessionTrigger.TriggerType.MANUAL,
            triggered_by_user=graph_user,
        )
        GraphSessionMessage.objects.create(
            session=session,
            created_at=timezone.now(),
            message_data={"message_type": "start"},
            uuid=uuid.uuid4(),
        )
        return session

    def test_session_and_its_messages_stay_as_they_were(self, graph, regular_user):
        membership = OrganizationUser.objects.get(user=regular_user, org=graph.org)
        session = self._session_with_message(graph, membership)
        graph_user_id = session.graph_user_id
        before = Session.objects.values().get(pk=session.pk)

        graph.delete()

        assert GraphOrganizationUser.all_objects.get(pk=graph_user_id).active is False
        assert Session.objects.values().get(pk=session.pk) == before
        assert Session.objects.get(pk=session.pk).graph_user_id == graph_user_id
        assert SessionTrigger.objects.get(session=session).triggered_by_user_id == graph_user_id
        assert GraphSessionMessage.objects.filter(session=session).count() == 1

    def test_binning_a_flow_costs_the_same_however_many_sessions_it_has(
        self, default_org, regular_user
    ):
        membership = OrganizationUser.objects.get(user=regular_user, org=default_org)

        def queries_to_bin(session_count):
            flow = Graph.objects.create(name=f"flow with {session_count}", org=default_org)
            sessions = [
                self._session_with_message(flow, membership) for _ in range(session_count)
            ]
            with CaptureQueriesContext(connection) as queries:
                flow.delete()
            for session in sessions:
                session.refresh_from_db()
                assert session.graph_user_id is not None
                assert SessionTrigger.objects.get(session=session).triggered_by_user_id == (
                    session.graph_user_id
                )
            return len(queries)

        assert queries_to_bin(5) == queries_to_bin(1)


@pytest.mark.django_db
class TestForwardFkExclusions:
    """Item 5: forward-FK targets are reached from their owner going forward,
    not backward — the reverse-relation walker never visits them, so they
    stay untouched even when their sole owner is soft-deleted."""

    def test_python_code_untouched_by_owning_graph_soft_delete(self, graph):
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        python_node = PythonNode.objects.create(graph=graph, python_code=code)

        graph.delete()

        python_node.refresh_from_db()
        assert python_node.active is False

        code.refresh_from_db()
        assert not isinstance(code, SoftDeleteFields)
        assert PythonCode.objects.filter(pk=code.pk).exists()

    def test_document_content_untouched_by_owning_collection_soft_delete(
        self, default_org
    ):
        collection = SourceCollection.objects.create(
            org=default_org, collection_name="Docs KB 2"
        )
        content = stored_document_content(b"keep me")
        document = DocumentMetadata.objects.create(
            source_collection=collection,
            document_content=content,
            file_name="keep_me.txt",
            file_type=DocumentMetadata.DocumentFileType.TXT,
            file_size=8,
        )

        collection.delete()

        document.refresh_from_db()
        assert document.active is False

        content.refresh_from_db()
        assert not isinstance(content, SoftDeleteFields)
        assert DocumentContent.objects.filter(pk=content.pk).exists()

    def test_graph_rag_index_config_untouched_by_owning_collection_soft_delete(
        self, default_org
    ):
        collection = SourceCollection.objects.create(
            org=default_org, collection_name="Docs KB 3"
        )
        base_rag_type = BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.GRAPH
        )
        index_config = GraphRagIndexConfig.objects.create()
        graph_rag = GraphRag.objects.create(
            base_rag_type=base_rag_type, index_config=index_config
        )

        collection.delete()

        graph_rag.refresh_from_db()
        assert graph_rag.active is False

        index_config.refresh_from_db()
        assert not isinstance(index_config, SoftDeleteFields)
        assert GraphRagIndexConfig.objects.filter(pk=index_config.pk).exists()


@pytest.mark.django_db
class TestScheduleTriggerNodeIsActiveUntouched:
    """Item 6: `ScheduleTriggerNode.is_active` is its own business field
    (enabled/disabled). It must not collide with the cascade's
    `active` field on the same model."""

    def test_is_active_business_field_survives_cascade(self, graph):
        node = ScheduleTriggerNode.objects.create(
            graph=graph, node_name="trigger_node", is_active=True
        )

        graph.delete()

        node.refresh_from_db()
        assert node.is_active is True
        assert node.active is False
        assert node.soft_deleted_at is not None


@pytest.mark.django_db
class TestSessionTriggerKeepsBinnedTriggerNodes:
    """The trigger-node links on SessionTrigger (related_name="+", hidden from
    Model._meta.get_fields() by default) are listed in
    SessionTrigger.soft_delete_kept_link_fields, so a restored session still names
    the node that started it. The nodes only have `SoftDeleteFields`, so they are
    binned through the graph root here."""

    def test_schedule_trigger_node_soft_delete_keeps_session_trigger_fk(self, graph):
        node = ScheduleTriggerNode.objects.create(
            graph=graph, node_name="trigger_node", is_active=True
        )
        session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)
        trigger = SessionTrigger.objects.create(
            session=session,
            trigger_type=SessionTrigger.TriggerType.SCHEDULE,
            schedule_trigger_node=node,
        )

        graph.delete()

        node.refresh_from_db()
        assert node.active is False
        trigger.refresh_from_db()
        assert trigger.schedule_trigger_node_id == node.pk

    def test_webhook_trigger_node_soft_delete_keeps_session_trigger_fk(self, graph):
        python_code = PythonCode.objects.create(
            code="def main(): return 1", entrypoint="main"
        )
        webhook_trigger = WebhookTrigger.objects.create(
            path="trigger-node-path", org=graph.org
        )
        node = WebhookTriggerNode.objects.create(
            graph=graph,
            node_name="trigger_node",
            python_code=python_code,
            webhook_trigger=webhook_trigger,
        )
        # WebhookTriggerNode's post_save signal (tables/signals/webhook_signals.py)
        # no longer auto-creates auth -- a WebhookTriggerAuth row only exists
        # once explicitly configured via WebhookTriggerService, so we create
        # one directly here to exercise the cascade against it.
        node_auth = WebhookTriggerAuth.objects.create(
            trigger=webhook_trigger, kind=WebhookTriggerAuthKind.WEBHOOK
        )
        session = Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)
        trigger = SessionTrigger.objects.create(
            session=session,
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            webhook_trigger_node=node,
        )

        graph.delete()

        node.refresh_from_db()
        assert node.active is False
        trigger.refresh_from_db()
        assert trigger.webhook_trigger_node_id == node.pk

        # WebhookTriggerAuth carries SoftDeleteFields, so when the graph
        # cascade reaches WebhookTrigger (via WebhookTriggerNode.webhook_trigger,
        # a SET_NULL FK that only nulls out -- the trigger row itself is
        # untouched by this cascade) it is the auth row's own FK to
        # WebhookTriggerNode's graph subtree that matters here: the auth is
        # keyed off `trigger`, not off the node, so it is unaffected by the
        # node's soft-delete and remains fully active.
        node_auth.refresh_from_db()
        assert node_auth.active is True
        assert node_auth.soft_deleted_at is None
        assert WebhookTriggerAuth.objects.filter(pk=node_auth.pk).exists()
        assert node_auth.trigger_id == webhook_trigger.pk


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("on_delete", "nullable", "error"),
    [
        (models.PROTECT, True, ProtectedError),
        (models.RESTRICT, True, RestrictedError),
        (models.DO_NOTHING, False, ImproperlyConfigured),
    ],
    ids=["protect", "restrict", "do-nothing-non-nullable"],
)
def test_blocking_relation_fails_the_delete_and_rolls_everything_back(mocker, graph, on_delete, nullable, error):
    """No PROTECT / RESTRICT / DO_NOTHING relation exists in the schema today, so one
    is injected into a real Graph's reverse-relation walk: DeleteService.delete()
    must raise and leave the graph untouched, not half soft-deleted."""
    relation = MagicMock()
    relation.field.remote_field.on_delete = on_delete
    relation.field.null = nullable
    # A model without SoftDeleteFields: these rules only apply to plain models.
    relation.field.model = object
    mocker.patch.object(_DeleteContext, "_get_reverse_relations", return_value=[relation])
    mocker.patch.object(_DeleteContext, "_get_related_objects", return_value=[MagicMock(spec=[])])

    with pytest.raises(error):
        DeleteService.delete(graph)

    graph.refresh_from_db()
    assert (graph.active, graph.soft_deleted_at) == (True, None)


@pytest.mark.django_db
class TestPostSaveListenerModelsBypassBatching:
    """A reverse relation to a model with a post_save receiver must never be
    routed through `_batch_soft_delete_cascade`'s `QuerySet.update()`, since
    that call never fires `post_save`. `ScheduleTriggerNode`,
    `WebhookTriggerNode` and `TelegramTriggerNode` publish a Redis event for
    the Manager service on every save via such a receiver
    (`tables/signals/schedule_signals.py`,
    `tables/signals/webhook_signals.py`,
    `tables/signals/telegram_signals.py`). `_is_soft_delete_cascade_relation`
    now returns False for these, sending them through the per-object
    `_process_related_object` -> `_handle_cascade` -> `DeleteService.delete`
    path instead, whose `_soft_delete` calls `obj.save()` and therefore
    still triggers the signal."""

    def test_schedule_trigger_node_post_save_signal_fires_on_cascaded_soft_delete(
        self, graph, redis_client_mock, django_capture_on_commit_callbacks
    ):
        # The "create" publish from objects.create() is queued for a commit that
        # never comes; only the cascade's own publish runs inside the capture below.
        node = ScheduleTriggerNode.objects.create(
            graph=graph, node_name="trigger_node", is_active=True
        )

        with django_capture_on_commit_callbacks(execute=True):
            graph.delete()

        node.refresh_from_db()
        assert node.active is False
        assert node.soft_deleted_at is not None

        assert redis_client_mock.publish.called
        channel, payload = redis_client_mock.publish.call_args.args
        assert channel == SCHEDULE_CHANNEL

        message = json.loads(payload)
        assert message["data"]["action"] == "update"
        assert message["data"]["node"]["id"] == node.pk

    def test_webhook_trigger_node_soft_delete_still_soft_deletes_on_cascade(
        self, graph, redis_client_mock
    ):
        """webhook_signals' post_save handler talks to the `webhook` service
        over HTTP rather than Redis, so it isn't asserted directly here (that
        would require mocking an HTTP client). This test instead locks in the
        outcome that matters for this change: the node is still soft-deleted
        correctly now that it takes the per-object path instead of the
        batched UPDATE."""
        python_code = PythonCode.objects.create(
            code="def main(): return 1", entrypoint="main"
        )
        node = WebhookTriggerNode.objects.create(
            graph=graph, node_name="trigger_node", python_code=python_code
        )

        graph.delete()

        node.refresh_from_db()
        assert node.active is False
        assert node.soft_deleted_at is not None


@pytest.mark.django_db
class TestBatchedCascadeQueryCountDoesNotGrowWithChildCount:
    """The batched-UPDATE optimization in `_batch_soft_delete_cascade` must
    keep issuing a single UPDATE per model regardless of how many children
    are soft-deleted through it. Compares total query count for a small vs.
    a large batch of plain (no post_save receiver, no M2M or reverse-relation
    descendants of its own) `GraphNote` children of the same `Graph` root —
    no growth confirms the batch path, not one `.save()` per object, is
    still in effect. `TaskNode` is deliberately avoided here: each one has its
    own reverse relations (its inline surface), walked per object, which
    would make query count grow for reasons unrelated to what this test
    checks."""

    def test_graph_note_cascade_query_count_is_flat(self, default_org):
        small_graph = Graph.objects.create(name="small-batch-graph", org=default_org)
        for index in range(2):
            GraphNote.objects.create(graph=small_graph, content=f"note_{index}")

        with CaptureQueriesContext(connection) as few:
            small_graph.delete()

        large_graph = Graph.objects.create(name="large-batch-graph", org=default_org)
        for index in range(20):
            GraphNote.objects.create(graph=large_graph, content=f"note_{index}")

        with CaptureQueriesContext(connection) as many:
            large_graph.delete()

        assert len(many) == len(few), "\n".join(
            query["sql"] for query in many.captured_queries
        )


@pytest.mark.django_db
class TestSoftDeleteBatch:
    """One DeleteService.delete() call stamps one batch id and one timestamp on
    every row it bins, so restore can bring back exactly that delete."""

    def test_root_and_every_child_share_one_batch_and_timestamp(self, graph):
        task_node = TaskNode.objects.create(graph=graph, node_name="task")
        edge = Edge.objects.create(graph=graph)
        # A post_save listener sends this model through the per-row path,
        # while the task node and edge go through the batched UPDATE.
        schedule_node = ScheduleTriggerNode.objects.create(graph=graph, node_name="cron")

        batch = DeleteService.delete(graph)

        rows = [
            Graph.all_objects.get(pk=graph.pk),
            TaskNode.all_objects.get(pk=task_node.pk),
            Edge.all_objects.get(pk=edge.pk),
            ScheduleTriggerNode.all_objects.get(pk=schedule_node.pk),
        ]
        assert batch is not None
        assert {row.soft_delete_batch for row in rows} == {batch}
        assert len({row.soft_deleted_at for row in rows}) == 1

    def test_separate_deletes_get_separate_batches(self, graph):
        task_node = TaskNode.objects.create(graph=graph, node_name="task")

        node_batch = DeleteService.delete(task_node)
        graph_batch = DeleteService.delete(graph)

        assert node_batch != graph_batch
        assert TaskNode.all_objects.get(pk=task_node.pk).soft_delete_batch == node_batch
        assert Graph.all_objects.get(pk=graph.pk).soft_delete_batch == graph_batch

    def test_soft_delete_returns_the_batch(self, graph):
        batch = graph.soft_delete()

        assert Graph.all_objects.get(pk=graph.pk).soft_delete_batch == batch

    def test_a_row_binned_on_its_own_keeps_its_batch_when_its_parent_is_deleted(self, graph):
        # ScheduleTriggerNode goes through the per-row path (post_save listener).
        schedule_node = ScheduleTriggerNode.objects.create(graph=graph, node_name="cron")
        node_batch = DeleteService.delete(schedule_node)

        graph_batch = DeleteService.delete(graph)

        assert node_batch != graph_batch
        assert ScheduleTriggerNode.all_objects.get(pk=schedule_node.pk).soft_delete_batch == node_batch

    def test_deleting_an_already_binned_root_changes_nothing(self, graph):
        # A second request (a double-click) loaded the flow before the first one binned it.
        stale_graph = Graph.objects.get(pk=graph.pk)
        first_batch = DeleteService.delete(graph)
        first_deleted_at = Graph.all_objects.get(pk=graph.pk).soft_deleted_at

        second_batch = DeleteService.delete(stale_graph)

        binned_graph = Graph.all_objects.get(pk=graph.pk)
        assert second_batch is None
        assert binned_graph.soft_delete_batch == first_batch
        assert binned_graph.soft_deleted_at == first_deleted_at


def _context_link_exists(task: AgentNodeTask, context_task: AgentNodeTask) -> bool:
    # Through the link table: the related manager would hide binned tasks.
    return AgentNodeTask.context_tasks.through.objects.filter(
        from_agentnodetask_id=task.pk, to_agentnodetask_id=context_task.pk
    ).exists()


@pytest.mark.django_db
class TestManyToManyOnDelete:
    """A deleted row keeps its own M2M links (restore needs them). Links from
    rows outside its batch are removed, so those rows don't point into the bin."""

    def test_flow_keeps_its_own_labels(self, graph):
        label = Label.objects.create(name="prod", org=graph.org)
        graph.labels.add(label)

        graph.delete()

        assert list(Graph.all_objects.get(pk=graph.pk).labels.all()) == [label]

    def test_links_between_rows_of_one_batch_survive(self, graph):
        agent_node = AgentNode.objects.create(graph=graph, node_name="agent")
        first_task = AgentNodeTask.objects.create(agent_node=agent_node, name="first", order=0)
        second_task = AgentNodeTask.objects.create(agent_node=agent_node, name="second", order=1)
        second_task.context_tasks.add(first_task)

        graph.delete()

        assert _context_link_exists(second_task, first_task)

    def test_incoming_link_from_outside_the_batch_is_removed_own_link_kept(self, graph):
        agent_node = AgentNode.objects.create(graph=graph, node_name="agent")
        binned_task = AgentNodeTask.objects.create(agent_node=agent_node, name="binned", order=0)
        live_task = AgentNodeTask.objects.create(agent_node=agent_node, name="live", order=1)
        earlier_task = AgentNodeTask.objects.create(agent_node=agent_node, name="earlier", order=2)
        live_task.context_tasks.add(binned_task)
        binned_task.context_tasks.add(earlier_task)

        DeleteService.delete(binned_task)

        assert AgentNodeTask.deleted_objects.filter(pk=binned_task.pk).exists()
        assert AgentNodeTask.objects.filter(pk=live_task.pk).exists()
        assert not _context_link_exists(live_task, binned_task)
        assert _context_link_exists(binned_task, earlier_task)

    def test_link_between_two_separately_binned_rows_survives(self, graph):
        agent_node = AgentNode.objects.create(graph=graph, node_name="agent")
        first_binned = AgentNodeTask.objects.create(agent_node=agent_node, name="first", order=0)
        later_binned = AgentNodeTask.objects.create(agent_node=agent_node, name="later", order=1)
        first_binned.context_tasks.add(later_binned)
        DeleteService.delete(first_binned)

        DeleteService.delete(later_binned)

        # Restoring `first_binned` must bring its own link back.
        assert _context_link_exists(first_binned, later_binned)

    def test_flow_delete_query_count_does_not_grow_with_linked_tasks(self, default_org):
        def flow_with_linked_tasks(name, task_count):
            flow = Graph.objects.create(name=name, org=default_org)
            agent_node = AgentNode.objects.create(graph=flow, node_name="agent")
            tasks = [
                AgentNodeTask.objects.create(agent_node=agent_node, name=f"task_{index}", order=index)
                for index in range(task_count)
            ]
            for task, context_task in zip(tasks[1:], tasks):
                task.context_tasks.add(context_task)
            return flow

        small_flow = flow_with_linked_tasks("small-linked-flow", 2)
        large_flow = flow_with_linked_tasks("large-linked-flow", 20)

        with CaptureQueriesContext(connection) as few:
            small_flow.delete()
        with CaptureQueriesContext(connection) as many:
            large_flow.delete()

        assert len(many) == len(few), "\n".join(query["sql"] for query in many.captured_queries)


@pytest.mark.django_db
class TestReferencesFromBinnedRowsAreDropped:
    """SET_NULL also reaches rows already in the recycle bin: otherwise a
    restored row comes back pointing at something deleted while it was binned."""

    def test_binned_flow_subflow_node_loses_subflow_deleted_later(self, graph):
        subflow = Graph.objects.create(org=graph.org, name="Sub")
        subflow_node = SubGraphNode.objects.create(graph=graph, node_name="sub", subgraph=subflow)
        graph.delete()

        subflow.delete()

        assert SubGraphNode.all_objects.get(pk=subflow_node.pk).subgraph_id is None

    def test_binned_flow_knowledge_node_loses_collection_deleted_later(self, graph, default_org):
        collection = SourceCollection.objects.create(org=default_org, collection_name="Docs")
        knowledge_node = KnowledgeNode.objects.create(graph=graph, source_collection=collection)
        graph.delete()

        collection.delete()

        assert KnowledgeNode.all_objects.get(pk=knowledge_node.pk).source_collection_id is None


@pytest.mark.django_db
class TestChildrenBinnedEarlierAreLeftAlone:
    """A child binned on its own had its subtree handled then. The parent's
    delete marks it visited without walking into it again or re-stamping it."""

    def test_flow_delete_does_not_walk_into_children_binned_earlier(self, default_org):
        def flow_with_binned_task_nodes(name, node_count):
            flow = Graph.objects.create(name=name, org=default_org)
            node_batches = {}
            for index in range(node_count):
                task_node = TaskNode.objects.create(graph=flow, node_name=f"task_{index}")
                node_batches[task_node.pk] = DeleteService.delete(task_node)
            return flow, node_batches

        small_flow, _ = flow_with_binned_task_nodes("small-binned-flow", 2)
        large_flow, large_node_batches = flow_with_binned_task_nodes("large-binned-flow", 20)

        with CaptureQueriesContext(connection) as few:
            small_flow.delete()
        with CaptureQueriesContext(connection) as many:
            large_flow.delete()

        assert len(many) == len(few), "\n".join(query["sql"] for query in many.captured_queries)
        assert dict(
            TaskNode.all_objects.filter(pk__in=large_node_batches).values_list("pk", "soft_delete_batch")
        ) == large_node_batches

    def test_per_row_child_binned_earlier_is_not_saved_again(self, graph, mocker):
        # ScheduleTriggerNode has a post_save listener, so it goes through the
        # per-row path; a second save() would republish it to the Manager.
        schedule_node = ScheduleTriggerNode.objects.create(graph=graph, node_name="cron")
        node_batch = DeleteService.delete(schedule_node)
        binned_at = ScheduleTriggerNode.all_objects.get(pk=schedule_node.pk).soft_deleted_at
        redis_service = mocker.patch("tables.signals.schedule_signals.RedisService")

        graph.delete()

        binned_node = ScheduleTriggerNode.all_objects.get(pk=schedule_node.pk)
        assert binned_node.soft_delete_batch == node_batch
        assert binned_node.soft_deleted_at == binned_at
        redis_service.return_value.redis_client.publish.assert_not_called()

    def test_stale_copy_of_a_restored_root_is_binned(self, graph):
        # The caller's instance was loaded while the flow was binned; the flow
        # has been restored since. Its delete() must bin it, not return early.
        graph.delete()
        Graph.all_objects.filter(pk=graph.pk).update(active=True, soft_deleted_at=None, soft_delete_batch=None)

        batch = DeleteService.delete(graph)

        assert batch is not None
        assert Graph.all_objects.get(pk=graph.pk).soft_delete_batch == batch


@pytest.mark.django_db
class TestOwnerVersusReferenceLinks:
    """A link row that only points at the deleted row (a surface using a tool)
    is removed for good, so restoring the target never re-links it. A link
    row that belongs to the deleted row goes to the bin in the same batch."""

    def test_tool_delete_removes_surface_links(self, python_code_tool, default_org, graph):
        surface = Surface.objects.create(org=default_org, name="S")
        surface_link = SurfacePythonTool.objects.create(
            surface=surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        inline_link = InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )

        python_code_tool.delete()

        assert not SurfacePythonTool.all_objects.filter(pk=surface_link.pk).exists()
        assert not InlineSurfacePythonTool.all_objects.filter(pk=inline_link.pk).exists()

    def test_tool_delete_removes_link_from_a_binned_flow(self, python_code_tool, graph):
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        inline_link = InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )
        graph.delete()

        python_code_tool.delete()

        assert not InlineSurfacePythonTool.all_objects.filter(pk=inline_link.pk).exists()

    def test_collection_delete_removes_knowledge_link(self, default_org, graph):
        collection = SourceCollection.objects.create(org=default_org, collection_name="KB")
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        knowledge_link = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface, collection=collection
        )

        collection.delete()

        assert not InlineSurfaceKnowledge.all_objects.filter(pk=knowledge_link.pk).exists()

    def test_owner_delete_keeps_its_links_in_the_batch(self, python_code_tool, default_org, graph):
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        tool_link = InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )
        knowledge_link = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface,
            collection=SourceCollection.objects.create(org=default_org, collection_name="KB"),
        )

        batch = graph.delete()

        assert InlineSurfacePythonTool.all_objects.get(pk=tool_link.pk).soft_delete_batch == batch
        assert InlineSurfaceKnowledge.all_objects.get(pk=knowledge_link.pk).soft_delete_batch == batch

    def test_collection_delete_drops_the_agent_rag_link(self, default_org):
        agent = Agent.objects.create(role="tester", goal="goal", org=default_org)
        collection = SourceCollection.objects.create(org=default_org, collection_name="KB")
        base_rag_type = BaseRagType.objects.create(
            rag_type=BaseRagType.RagType.NAIVE, source_collection=collection
        )
        naive_rag = NaiveRag.objects.create(base_rag_type=base_rag_type)
        link = AgentNaiveRag.objects.create(agent=agent, naive_rag=naive_rag)

        collection.delete()

        assert not AgentNaiveRag.all_objects.filter(pk=link.pk).exists()
        assert NaiveRag.all_objects.get(pk=naive_rag.pk).active is False

    def test_link_reached_through_owner_and_target_in_one_call_stays_binned(
        self, python_code_tool, graph
    ):
        # No current delete path reaches one link both ways, so one context
        # deletes the owner's flow and the referenced tool together.
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        tool_link = InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )
        context = _DeleteContext(org_guard=CascadeOrgGuard.for_root(graph))

        context.delete(graph)
        context.delete(python_code_tool)
        context.finish()

        assert InlineSurfacePythonTool.all_objects.get(pk=tool_link.pk).soft_delete_batch == context.batch

    def test_every_reference_field_is_a_cascade_foreign_key(self):
        # The reference check runs before the PROTECT/RESTRICT/SET_* rules, so a
        # marked non-CASCADE field would silently bypass them.
        marked = [
            (model, field_name)
            for model in apps.get_models()
            for field_name in getattr(model, "soft_delete_reference_fields", ())
        ]

        assert marked
        for model, field_name in marked:
            field = model._meta.get_field(field_name)
            assert field.many_to_one or field.one_to_one, f"{model._meta.label}.{field_name} is not a FK"
            assert field.remote_field.on_delete is models.CASCADE, f"{model._meta.label}.{field_name}"


@pytest.mark.django_db
class TestOwnedChildrenGoToTheBinWithTheirOwner:
    """Children that only belong to their owner are binned with it, in its batch,
    so a restore brings them back instead of losing them for good."""

    def test_knowledge_node_search_configs_go_to_the_bin_with_their_flow(self, graph):
        knowledge_node = KnowledgeNode.objects.create(graph=graph)
        configs = [
            model.objects.create(knowledge_node=knowledge_node)
            for model in (
                KnowledgeNodeNaiveRagSearchConfig,
                KnowledgeNodeGraphRagBasicSearchConfig,
                KnowledgeNodeGraphRagLocalSearchConfig,
                KnowledgeNodeGraphRagGlobalSearchConfig,
                KnowledgeNodeGraphRagDriftSearchConfig,
            )
        ]

        batch = graph.delete()

        for config in configs:
            assert type(config).all_objects.get(pk=config.pk).soft_delete_batch == batch, type(config)

    def test_inline_surface_search_configs_go_to_the_bin_with_their_flow(self, graph, default_org):
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        knowledge_link = InlineSurfaceKnowledge.objects.create(
            inline_surface=inline_surface,
            collection=SourceCollection.objects.create(org=default_org, collection_name="KB"),
        )
        global_config = InlineSurfaceGraphGlobalSearchConfig.objects.create(surface_knowledge=knowledge_link)
        drift_config = InlineSurfaceGraphDriftSearchConfig.objects.create(surface_knowledge=knowledge_link)

        batch = graph.delete()

        assert InlineSurfaceGraphGlobalSearchConfig.all_objects.get(pk=global_config.pk).soft_delete_batch == batch
        assert InlineSurfaceGraphDriftSearchConfig.all_objects.get(pk=drift_config.pk).soft_delete_batch == batch

    def test_favorite_goes_to_the_bin_with_its_tool(self, python_code_tool, regular_user):
        favorite = PythonCodeToolFavorite.objects.create(user=regular_user, tool=python_code_tool)

        batch = python_code_tool.delete()

        assert PythonCodeToolFavorite.all_objects.get(pk=favorite.pk).soft_delete_batch == batch

    def test_agent_inline_surface_search_configs_go_to_the_bin_with_their_flow(self, graph, default_org):
        agent_inline_surface = AgentInlineSurface.objects.create(
            agent_node=AgentNode.objects.create(graph=graph, node_name="agent")
        )
        knowledge_link = AgentInlineSurfaceKnowledge.objects.create(
            agent_inline_surface=agent_inline_surface,
            collection=SourceCollection.objects.create(org=default_org, collection_name="KB"),
        )
        global_config = AgentInlineSurfaceGraphGlobalSearchConfig.objects.create(surface_knowledge=knowledge_link)
        drift_config = AgentInlineSurfaceGraphDriftSearchConfig.objects.create(surface_knowledge=knowledge_link)

        batch = graph.delete()

        assert AgentInlineSurfaceGraphGlobalSearchConfig.all_objects.get(pk=global_config.pk).soft_delete_batch == batch
        assert AgentInlineSurfaceGraphDriftSearchConfig.all_objects.get(pk=drift_config.pk).soft_delete_batch == batch


@pytest.mark.django_db
class TestSoftDeleteStateStaysOutOfApiImportAndCopy:
    """Only DeleteService (and restore) write the soft-delete fields: clients,
    import files and copies never do."""

    @pytest.mark.parametrize(
        "serializer_class",
        [
            RealtimeAgentDefinitionSerializer,
            _NaiveSearchConfigImportSerializer,
            _GraphBasicSearchConfigImportSerializer,
            _GraphLocalSearchConfigImportSerializer,
            _GraphGlobalSearchConfigImportSerializer,
            _GraphDriftSearchConfigImportSerializer,
        ],
        ids=lambda serializer_class: serializer_class.__name__,
    )
    def test_serializer_does_not_expose_soft_delete_fields(self, serializer_class):
        assert not set(serializer_class().fields) & set(SOFT_DELETE_FIELD_NAMES)

    def test_copying_a_knowledge_node_does_not_copy_its_soft_delete_state(self, graph):
        knowledge_node = KnowledgeNode.objects.create(graph=graph)
        config = KnowledgeNodeNaiveRagSearchConfig.objects.create(knowledge_node=knowledge_node)
        KnowledgeNodeNaiveRagSearchConfig.objects.filter(pk=config.pk).update(soft_delete_batch=uuid.uuid4())

        new_node = copy_knowledge_node(
            graph,
            KnowledgeNode.objects.get(pk=knowledge_node.pk),
            user=None,
            node_number=None,
            actor=None,
            file_access=_FileAccessCopy.for_user(None, graph.org_id),
        )

        new_config = KnowledgeNodeNaiveRagSearchConfig.objects.get(knowledge_node=new_node)
        assert new_config.active is True
        assert new_config.soft_delete_batch is None

    def test_imported_knowledge_node_config_ignores_soft_delete_state_in_the_file(self, graph, default_org):
        id_mapper = IDMapper()
        id_mapper.map(EntityType.GRAPH, 1, graph.id)
        data = {
            "graph": 1,
            "node_name": "kb",
            "naive_search_config": {
                "active": False,
                "soft_deleted_at": "2026-01-01T00:00:00Z",
                "soft_delete_batch": "11111111-1111-1111-1111-111111111111",
            },
        }

        node = KnowledgeNodeStrategy().create_entity(data, id_mapper, org_id=default_org.id)

        config = KnowledgeNodeNaiveRagSearchConfig.all_objects.get(knowledge_node=node)
        assert config.active is True
        assert config.soft_deleted_at is None
        assert config.soft_delete_batch is None

    def test_inline_surface_copy_does_not_copy_soft_delete_state(self, python_code_tool, graph):
        inline_surface = InlineSurface.objects.create(
            task_node=TaskNode.objects.create(graph=graph, node_name="t")
        )
        tool_link = InlineSurfacePythonTool.objects.create(
            inline_surface=inline_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )

        copied_values = copied_field_values(tool_link, exclude={"inline_surface"})

        assert not set(copied_values) & set(SOFT_DELETE_FIELD_NAMES)


def _agent_definition(org, name="Agent"):
    return AgentDefinition.objects.create(
        org=org, name=name, instruction_list=[{"name": "Instruction_1.md", "content": "x"}]
    )


@pytest.mark.django_db
class TestCascadeStaysInTheRootsOrg:
    """A delete or purge that would bin, null, unlink or remove a row of another
    organization raises CrossOrgCascadeError and changes nothing. The API refuses
    such links, so these tests write them straight to the database."""

    def test_cascade_into_another_orgs_row_raises_and_bins_nothing(self, acme, beta):
        agent = _agent_definition(acme)
        own_surface = Surface.objects.create(org=acme, name="Own", owner_agent=agent)
        foreign_surface = Surface.objects.create(org=beta, name="Foreign", owner_agent=agent)

        with pytest.raises(CrossOrgCascadeError):
            DeleteService.delete(agent)

        rows = [
            AgentDefinition.all_objects.get(pk=agent.pk),
            Surface.all_objects.get(pk=own_surface.pk),
            Surface.all_objects.get(pk=foreign_surface.pk),
        ]
        assert [(row.active, row.soft_delete_batch) for row in rows] == [(True, None)] * 3

    def test_set_null_on_another_orgs_row_raises_and_keeps_its_link(self, acme, beta):
        acme_flow = Graph.objects.create(org=acme, name="Acme")
        beta_flow = Graph.objects.create(org=beta, name="Beta")
        beta_node = SubGraphNode.objects.create(graph=beta_flow, node_name="sub", subgraph=acme_flow)

        with pytest.raises(CrossOrgCascadeError):
            DeleteService.delete(acme_flow)

        assert Graph.objects.filter(pk=acme_flow.pk).exists()
        assert SubGraphNode.objects.get(pk=beta_node.pk).subgraph_id == acme_flow.pk

    def test_removing_another_orgs_m2m_link_raises_and_keeps_it(self, acme, beta):
        label = Label.objects.create(name="prod", org=acme)
        beta_flow = Graph.objects.create(org=beta, name="Beta")
        beta_flow.labels.add(label)

        with pytest.raises(CrossOrgCascadeError):
            DeleteService.delete(label)

        assert Label.objects.filter(pk=label.pk).exists()
        assert list(beta_flow.labels.all()) == [label]

    def test_root_owned_by_two_orgs_raises(self, acme, beta):
        node = CrewNode.objects.create(
            graph=Graph.objects.create(org=acme, name="Acme"),
            node_name="crew",
            crew=Crew.objects.create(org=beta, name="Beta crew"),
        )

        with pytest.raises(CrossOrgCascadeError):
            DeleteService.delete(node)

        assert CrewNode.objects.filter(pk=node.pk).exists()

    def test_same_org_and_orgless_rows_still_cascade(self, acme, python_code_tool):
        agent = _agent_definition(acme)
        own_surface = Surface.objects.create(org=acme, name="Own", owner_agent=agent)
        # A shared built-in (no org) the surface uses: a reference link, removed for good.
        tool_link = SurfacePythonTool.objects.create(
            surface=own_surface, python_tool=python_code_tool, mode=ToolMode.ALLOW
        )

        batch = DeleteService.delete(agent)

        assert Surface.deleted_objects.filter(pk=own_surface.pk, soft_delete_batch=batch).exists()
        assert SurfacePythonTool.all_objects.get(pk=tool_link.pk).soft_delete_batch == batch

    def test_orgless_root_reaches_every_org(self, acme, beta, python_code_tool):
        # A built-in tool binned by the upload_tools command isn't one org's delete.
        links = [
            SurfacePythonTool.objects.create(
                surface=Surface.objects.create(org=org, name=f"Uses {org.name}"),
                python_tool=python_code_tool,
                mode=ToolMode.ALLOW,
            )
            for org in (acme, beta)
        ]

        DeleteService.delete(python_code_tool)

        assert not SurfacePythonTool.all_objects.filter(pk__in=[link.pk for link in links]).exists()

    def test_purge_reaching_another_orgs_row_raises_and_deletes_nothing(self, acme, beta):
        agent = _agent_definition(acme)
        DeleteService.delete(agent)
        # Written after the agent was binned, so only the purge reaches it.
        foreign_surface = Surface.objects.create(org=beta, name="Foreign", owner_agent=agent)

        with pytest.raises(CrossOrgCascadeError):
            AgentDefinition.all_objects.get(pk=agent.pk).purge()

        assert AgentDefinition.deleted_objects.filter(pk=agent.pk).exists()
        assert Surface.objects.filter(pk=foreign_surface.pk, owner_agent=agent).exists()

    def test_purge_within_one_org_still_removes_the_subtree(self, acme):
        agent = _agent_definition(acme)
        own_surface = Surface.objects.create(org=acme, name="Own", owner_agent=agent)
        DeleteService.delete(agent)

        AgentDefinition.all_objects.get(pk=agent.pk).purge()

        assert not AgentDefinition.all_objects.filter(pk=agent.pk).exists()
        assert not Surface.all_objects.filter(pk=own_surface.pk).exists()


class TestOrgPaths:
    def test_own_org_column_is_the_only_path(self):
        assert org_paths(Surface) == ("org_id",)

    def test_a_node_is_owned_through_its_flow_not_the_flow_it_calls(self):
        # SubGraphNode.subgraph is SET_NULL: a reference, not an owner.
        assert org_paths(SubGraphNode) == ("graph__org_id",)

    def test_reference_fields_are_not_owners(self):
        assert org_paths(SurfacePythonTool) == ("surface__org_id",)

    def test_a_row_with_two_owners_has_two_paths(self):
        assert org_paths(CrewNode) == ("graph__org_id", "crew__org_id")

    def test_a_model_without_an_org_has_no_path(self):
        assert org_paths(PythonCode) == ()

    def test_no_model_is_cut_off_by_the_owner_hop_limit(self, monkeypatch):
        # A model past the limit gets no path and silently loses the guard: raise the
        # limit when this fails.
        every_model = apps.get_models()
        within_limit = {
            model: cascade_org_guard._org_paths(model, frozenset({model})) for model in every_model
        }
        monkeypatch.setattr(cascade_org_guard, "_MAX_OWNER_HOPS", 50)
        unlimited = {
            model: cascade_org_guard._org_paths(model, frozenset({model})) for model in every_model
        }

        cut_off = sorted(
            model._meta.label for model in every_model if within_limit[model] != unlimited[model]
        )
        assert cut_off == []
