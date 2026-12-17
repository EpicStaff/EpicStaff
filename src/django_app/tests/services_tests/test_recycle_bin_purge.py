"""PurgeService: a binned root goes for good, with what cascades from it."""

from datetime import timedelta
from unittest import mock

import pytest
from django.utils import timezone

from agents.models import AgentDefinition, Surface
from rbac.models import Organization
from realtime.models import RealtimeChannel, TwilioChannel
from src.shared.enums.knowledge_new import RAGStrategy
from tables.clients.errors import ClientNotAvailableError, ClientResourceNotFoundError
from tables.exceptions import NotInRecycleBinError
from tables.models import (
    Agent,
    AgentPythonCodeToolConfigs,
    Crew,
    CrewNode,
    DocumentContent,
    DocumentMetadata,
    Graph,
    PythonCode,
    SourceCollection,
    StorageFile,
    TaskNode,
)
from tables.models.knowledge_models import BaseRagType, GraphRag, GraphRagIndexConfig
from tables.services.cascade_org_guard import CascadeOrgGuard
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.soft_delete import DeleteService
from tables.services.storage_service.manager import StorageManager
from tables.services.storage_service.recycle_bin import StorageRecycleBinService
from tests.rbac_cross_org_fixtures import acme, beta  # noqa: F401  -- fixtures
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file
from tests.knowledge_content import stored_document_content
from tools.models import PythonCodeTool, PythonCodeToolConfig

KNOWLEDGE_DELETE = "tables.clients.KnowledgeClient.delete"


def _collection_with_graph_rag(org):
    collection = SourceCollection.objects.create(org=org, collection_name="Graph docs")
    base_rag_type = BaseRagType.objects.create(rag_type=BaseRagType.RagType.GRAPH, source_collection=collection)
    index_config = GraphRagIndexConfig.objects.create()
    graph_rag = GraphRag.objects.create(base_rag_type=base_rag_type, index_config=index_config)
    return collection, graph_rag, index_config


@pytest.mark.django_db
class TestPurge:
    def test_purge_removes_a_binned_flow_and_its_nodes(self, graph):
        node = TaskNode.objects.create(graph=graph, node_name="task")
        graph.delete()

        PurgeService.purge(Graph.all_objects.get(pk=graph.pk), actor="test")

        assert not Graph.all_objects.filter(pk=graph.pk).exists()
        assert not TaskNode.all_objects.filter(pk=node.pk).exists()


@pytest.mark.django_db
class TestPurgeCollectionGraphRag:
    """The knowledge-service call runs on commit, so the tests run the commit callbacks."""

    def test_purge_drops_the_index_config_and_the_knowledge_index(
        self, default_org, django_capture_on_commit_callbacks
    ):
        collection, graph_rag, index_config = _collection_with_graph_rag(default_org)
        collection.delete()

        with mock.patch(KNOWLEDGE_DELETE) as knowledge_delete, django_capture_on_commit_callbacks(execute=True):
            PurgeService.purge(SourceCollection.all_objects.get(pk=collection.pk), actor="test")

        assert not GraphRag.all_objects.filter(pk=graph_rag.pk).exists()
        assert not GraphRagIndexConfig.objects.filter(pk=index_config.pk).exists()
        knowledge_delete.assert_called_once_with(strategy=RAGStrategy.GRAPH, rag_id=graph_rag.pk)

    @pytest.mark.parametrize("error", [ClientResourceNotFoundError("gone"), ClientNotAvailableError("down")])
    def test_a_knowledge_service_failure_does_not_undo_the_purge(
        self, default_org, error, django_capture_on_commit_callbacks
    ):
        collection, graph_rag, _ = _collection_with_graph_rag(default_org)
        collection.delete()

        with mock.patch(KNOWLEDGE_DELETE, side_effect=error), django_capture_on_commit_callbacks(execute=True):
            PurgeService.purge(SourceCollection.all_objects.get(pk=collection.pk), actor="test")

        assert not SourceCollection.all_objects.filter(pk=collection.pk).exists()
        assert not GraphRag.all_objects.filter(pk=graph_rag.pk).exists()

    def test_a_failed_purge_leaves_the_knowledge_index_alone(self, default_org, django_capture_on_commit_callbacks):
        collection, _, index_config = _collection_with_graph_rag(default_org)

        with (
            mock.patch(KNOWLEDGE_DELETE) as knowledge_delete,
            django_capture_on_commit_callbacks(execute=True) as callbacks,
            pytest.raises(NotInRecycleBinError),
        ):
            PurgeService.purge(collection, actor="test")

        assert callbacks == []
        knowledge_delete.assert_not_called()
        assert GraphRagIndexConfig.objects.filter(pk=index_config.pk).exists()


def _backdate(model, row, days):
    model.all_objects.filter(pk=row.pk).update(soft_deleted_at=timezone.now() - timedelta(days=days))


def _binned_flow(org, name, days_ago):
    """A deleted flow with one node, deleted `days_ago` days ago (flow and node share the time)."""
    graph = Graph.objects.create(org=org, name=name)
    node = TaskNode.objects.create(graph=graph, node_name="task")
    graph.delete()
    batch = Graph.all_objects.get(pk=graph.pk).soft_delete_batch
    for model in (Graph, TaskNode):
        model.all_objects.filter(soft_delete_batch=batch).update(
            soft_deleted_at=timezone.now() - timedelta(days=days_ago)
        )
    return graph, node


@pytest.fixture
def storage_manager():
    manager = StorageManager(InMemoryStorageBackend(organization_prefix=""))
    with mock.patch("tables.services.recycle_bin.purge_service.get_storage_manager", return_value=manager):
        yield manager


@pytest.fixture
def storage_org(db):
    return Organization.objects.create(name="Purge storage org")


@pytest.mark.django_db
class TestPurgeExpired:
    @pytest.fixture(autouse=True)
    def retention_seven_days(self, settings, storage_manager):
        settings.RECYCLE_BIN_RETENTION_DAYS = 7

    def test_an_expired_flow_goes_with_its_nodes(self, default_org):
        graph, node = _binned_flow(default_org, "Old", days_ago=8)

        result = PurgeService.purge_expired()

        assert result["tables.Graph"] == 1
        assert not Graph.all_objects.filter(pk=graph.pk).exists()
        assert not TaskNode.all_objects.filter(pk=node.pk).exists()

    @pytest.mark.parametrize(
        ("retention_days", "days_ago", "purged"),
        [(7, 6, False), (1, 2, True)],
        ids=["within-retention", "shorter-retention-setting"],
    )
    def test_a_flow_goes_only_once_the_retention_setting_has_passed(
        self, default_org, settings, retention_days, days_ago, purged
    ):
        settings.RECYCLE_BIN_RETENTION_DAYS = retention_days
        graph, _ = _binned_flow(default_org, "Binned", days_ago=days_ago)

        result = PurgeService.purge_expired()

        assert Graph.deleted_objects.filter(pk=graph.pk).exists() is not purged
        assert result.get("tables.Graph") == (1 if purged else None)

    def test_a_node_deleted_on_its_own_goes_and_its_live_flow_stays(self, default_org):
        graph = Graph.objects.create(org=default_org, name="Live")
        node = TaskNode.objects.create(graph=graph, node_name="removed")
        DeleteService.delete(node)
        _backdate(TaskNode, node, 8)
        assert TaskNode.deleted_objects.filter(pk=node.pk).exists()

        PurgeService.purge_expired()

        assert Graph.objects.filter(pk=graph.pk).exists()
        assert not TaskNode.all_objects.filter(pk=node.pk).exists()

    def test_legacy_rows_without_a_batch_expire_too(self, default_org):
        old, _ = _binned_flow(default_org, "Legacy old", days_ago=8)
        recent, _ = _binned_flow(default_org, "Legacy recent", days_ago=2)
        Graph.all_objects.filter(pk__in=[old.pk, recent.pk]).update(soft_delete_batch=None)

        PurgeService.purge_expired()

        assert not Graph.all_objects.filter(pk=old.pk).exists()
        assert Graph.deleted_objects.filter(pk=recent.pk).exists()

    def test_built_in_tools_without_an_org_expire(self):
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        tool = PythonCodeTool.objects.create(name="Gone built-in", description="d", python_code=code, built_in=True)
        tool.delete()
        _backdate(PythonCodeTool, tool, 8)

        PurgeService.purge_expired()

        assert not PythonCodeTool.all_objects.filter(pk=tool.pk).exists()

    def test_with_realtime_off_an_expired_voice_channel_still_goes_with_its_number(
        self, default_org, settings
    ):
        """Voice off hides the bin, but must not keep a channel and its number past retention."""
        settings.REALTIME_ENABLED = False
        channel = RealtimeChannel.objects.create(org=default_org, name="Support line")
        TwilioChannel.objects.create(channel=channel, phone_number="+15550001111")
        channel.delete()
        batch = RealtimeChannel.all_objects.get(pk=channel.pk).soft_delete_batch
        for model in (RealtimeChannel, TwilioChannel):
            model.all_objects.filter(soft_delete_batch=batch).update(
                soft_deleted_at=timezone.now() - timedelta(days=8)
            )

        result = PurgeService.purge_expired()

        assert result["realtime.RealtimeChannel"] == 1
        assert not RealtimeChannel.all_objects.filter(pk=channel.pk).exists()
        assert not TwilioChannel.all_objects.filter(pk=channel.pk).exists()

    def test_an_expired_storage_batch_goes_with_its_trash_objects(self, storage_org, storage_manager):
        seed_file(storage_manager._backend, storage_org.id, "docs/a.txt", b"a")
        storage_manager.delete(storage_org.id, "docs/a.txt", user=None)
        row = StorageFile.all_objects.get(org=storage_org, path="docs/a.txt")
        _backdate(StorageFile, row, 8)

        result = PurgeService.purge_expired()

        assert result["tables.StorageFile"] == 1
        assert not StorageFile.all_objects.filter(pk=row.pk).exists()
        assert not any(".recycle-bin/" in key for key in storage_manager._backend._objects)

    def test_a_restored_storage_file_survives_the_bin_expiring(self, storage_org, storage_manager):
        seed_file(storage_manager._backend, storage_org.id, "docs/a.txt", b"a")
        seed_file(storage_manager._backend, storage_org.id, "docs/b.txt", b"b")
        storage_manager.delete(storage_org.id, "docs/a.txt", user=None)
        storage_manager.delete(storage_org.id, "docs/b.txt", user=None)
        StorageRecycleBinService(storage_manager).restore(
            storage_org.id, StorageFile.deleted_objects.get(org=storage_org, path="docs/a.txt").pk
        )
        StorageFile.deleted_objects.filter(org=storage_org).update(soft_deleted_at=timezone.now() - timedelta(days=8))

        PurgeService.purge_expired()

        assert StorageFile.objects.filter(org=storage_org, path="docs/a.txt").exists()
        assert not StorageFile.all_objects.filter(org=storage_org, path="docs/b.txt").exists()
        assert storage_manager._backend._objects[f"org_{storage_org.id}/docs/a.txt"][0] == b"a"

    def test_an_expired_collection_drops_content_only_it_used(
        self, default_org, knowledge_bucket, django_capture_on_commit_callbacks
    ):
        mine = stored_document_content(b"only mine")
        shared = stored_document_content(b"shared")
        collection = SourceCollection.objects.create(org=default_org, collection_name="Old docs")
        live = SourceCollection.objects.create(org=default_org, collection_name="Live docs")
        for target, content, name in ((collection, mine, "m.txt"), (collection, shared, "s.txt"), (live, shared, "s.txt")):
            DocumentMetadata.objects.create(
                source_collection=target, document_content=content, file_name=name, file_type="txt", file_size=1
            )
        collection.delete()
        _backdate(SourceCollection, collection, 8)

        with django_capture_on_commit_callbacks(execute=True):
            PurgeService.purge_expired()

        assert not SourceCollection.all_objects.filter(pk=collection.pk).exists()
        assert not DocumentContent.objects.filter(id=mine.id).exists()
        assert DocumentContent.objects.filter(id=shared.id).exists()
        assert mine.object_key not in knowledge_bucket.files
        assert knowledge_bucket.files[shared.object_key] == b"shared"

    def test_one_failing_root_does_not_stop_the_run_and_keeps_its_children(self, default_org):
        failing, failing_node = _binned_flow(default_org, "Fails", days_ago=8)
        other, _ = _binned_flow(default_org, "Goes", days_ago=8)
        real_purge = PurgeService.purge

        def fail_for_one(root, *, actor):
            if root.pk == failing.pk:
                raise RuntimeError("boom")
            real_purge(root, actor=actor)

        with mock.patch.object(PurgeService, "purge", side_effect=fail_for_one):
            PurgeService.purge_expired()

        assert not Graph.all_objects.filter(pk=other.pk).exists()
        assert Graph.deleted_objects.filter(pk=failing.pk).exists()
        # Still with its node: restoring the flow must bring the node back.
        assert TaskNode.deleted_objects.filter(pk=failing_node.pk).exists()

    def test_an_undeletable_row_does_not_block_the_rest_of_its_model(self, default_org):
        graph = Graph.objects.create(org=default_org, name="Live")
        nodes = [TaskNode.objects.create(graph=graph, node_name=f"removed {index}") for index in range(3)]
        for node in nodes:
            DeleteService.delete(node)
            _backdate(TaskNode, node, 8)
        stuck = min(nodes, key=lambda node: node.pk)  # in the first chunk on every run
        real_delete = PurgeService._delete_locked

        def refuse_the_stuck_one(model, expired, org_guard, pks):
            if model is TaskNode and stuck.pk in pks:
                raise RuntimeError("protected")
            return real_delete(model, expired, org_guard, pks)

        with mock.patch.object(PurgeService, "_delete_locked", side_effect=refuse_the_stuck_one):
            PurgeService.purge_expired()

        assert TaskNode.deleted_objects.filter(pk=stuck.pk).exists()
        assert not TaskNode.all_objects.filter(pk__in=[node.pk for node in nodes if node.pk != stuck.pk]).exists()

    def test_a_chunk_that_cannot_be_split_by_org_is_swept_row_by_row_and_the_run_goes_on(self, default_org):
        graph = Graph.objects.create(org=default_org, name="Live")
        nodes = [TaskNode.objects.create(graph=graph, node_name=f"removed {index}") for index in range(3)]
        for node in nodes:
            DeleteService.delete(node)
            _backdate(TaskNode, node, 8)
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        tool = PythonCodeTool.objects.create(name="Other model", description="d", python_code=code, built_in=True)
        config = PythonCodeToolConfig.objects.create(org=default_org, tool=tool, name="Other model config")
        _bin_on_its_own(PythonCodeToolConfig, config, days_ago=8)
        real_per_org = CascadeOrgGuard.per_org

        # Only the chunk split (quiet) fails; the row-by-row pass splits each row normally.
        def fail_the_chunk_split(model, pks, using=None, *, log_refusal=True):
            if model is TaskNode and not log_refusal:
                raise RuntimeError("split failed")
            return real_per_org(model, pks, using, log_refusal=log_refusal)

        with mock.patch.object(CascadeOrgGuard, "per_org", side_effect=fail_the_chunk_split):
            result = PurgeService.purge_expired()

        assert result["tables.TaskNode"] == 3
        assert not TaskNode.all_objects.filter(pk__in=[node.pk for node in nodes]).exists()
        assert not PythonCodeToolConfig.all_objects.filter(pk=config.pk).exists()


def _bin_on_its_own(model, row, days_ago):
    """Bin a leftover row straight in the database, as nothing else holds it, `days_ago` days ago."""
    model.all_objects.filter(pk=row.pk).update(
        active=False, soft_deleted_at=timezone.now() - timedelta(days=days_ago)
    )


def _tool_config(org, tool, name):
    return PythonCodeToolConfig.objects.create(org=org, tool=tool, name=name)


@pytest.mark.django_db
class TestSweepStaysInEachRowsOrg:
    """The sweep of leftover expired rows deletes rows of many organizations at once.
    Each row's delete must stay in that row's own organization: a row whose delete
    reaches another organization's row is kept in the bin, and the rest
    are still swept. The API refuses such links, so these tests write them straight
    to the database."""

    @pytest.fixture(autouse=True)
    def retention_seven_days(self, settings, storage_manager):
        settings.RECYCLE_BIN_RETENTION_DAYS = 7

    def test_a_row_whose_delete_reaches_another_org_is_kept_and_the_rest_swept(
        self, acme, beta, python_code_tool
    ):
        reaching = _tool_config(acme, python_code_tool, "Reaches beta")
        own = _tool_config(acme, python_code_tool, "Acme only")
        other_org = _tool_config(beta, python_code_tool, "Beta only")
        beta_agent = Agent.objects.create(org=beta, role="beta", goal="goal")
        foreign_link = AgentPythonCodeToolConfigs.objects.create(
            agent=beta_agent, pythoncodetoolconfig=reaching
        )
        for config in (reaching, own, other_org):
            _bin_on_its_own(PythonCodeToolConfig, config, days_ago=8)

        result = PurgeService.purge_expired()

        assert result["tools.PythonCodeToolConfig"] == 2
        assert list(PythonCodeToolConfig.all_objects.values_list("pk", flat=True)) == [reaching.pk]
        assert PythonCodeToolConfig.deleted_objects.filter(pk=reaching.pk).exists()
        assert AgentPythonCodeToolConfigs.objects.filter(pk=foreign_link.pk).exists()

    def test_a_row_owned_by_two_orgs_is_kept_and_the_rest_swept(self, acme, beta):
        acme_flow = Graph.objects.create(org=acme, name="Acme")
        two_orgs = CrewNode.objects.create(
            graph=acme_flow, node_name="foreign crew", crew=Crew.objects.create(org=beta, name="Beta")
        )
        own = CrewNode.objects.create(
            graph=acme_flow, node_name="own crew", crew=Crew.objects.create(org=acme, name="Acme")
        )
        for node in (two_orgs, own):
            _bin_on_its_own(CrewNode, node, days_ago=8)

        PurgeService.purge_expired()

        assert CrewNode.deleted_objects.filter(pk=two_orgs.pk).exists()
        assert not CrewNode.all_objects.filter(pk=own.pk).exists()

    def test_a_root_whose_purge_reaches_another_org_is_kept(self, acme, beta):
        reaching, own = (
            AgentDefinition.objects.create(
                org=acme, name=name, instruction_list=[{"name": "Instruction_1.md", "content": "x"}]
            )
            for name in ("Reaches beta", "Acme only")
        )
        for agent in (reaching, own):
            DeleteService.delete(agent)
            _backdate(AgentDefinition, agent, 8)
        # Written after the agent was binned, so only the purge reaches it.
        foreign_surface = Surface.objects.create(org=beta, name="Beta surface", owner_agent=reaching)

        result = PurgeService.purge_expired()

        assert result["agents.AgentDefinition"] == 1
        assert AgentDefinition.deleted_objects.filter(pk=reaching.pk).exists()
        assert not AgentDefinition.all_objects.filter(pk=own.pk).exists()
        assert Surface.objects.filter(pk=foreign_surface.pk, owner_agent=reaching).exists()

    def test_rows_of_several_orgs_are_swept_together(self, acme, beta):
        nodes = []
        for org in (acme, beta):
            graph = Graph.objects.create(org=org, name=f"Live {org.name}")
            node = TaskNode.objects.create(graph=graph, node_name="removed")
            DeleteService.delete(node)
            _backdate(TaskNode, node, 8)
            nodes.append(node)

        result = PurgeService.purge_expired()

        assert result["tables.TaskNode"] == 2
        assert not TaskNode.all_objects.filter(pk__in=[node.pk for node in nodes]).exists()
