from django.core.files.storage import default_storage
from django.db.models import Q, QuerySet
from loguru import logger
from rbac.governance.delete_collector import ModelCount
from rbac.governance.organization_deletion import OrganizationDeletionCounts, PostCommitCleanup
from rbac.models import Organization
from redis.exceptions import RedisError
from src.shared.redis_keys import org_spend_limits_key
from tables.exceptions import OrganizationStoragePurgeError
from tables.models.base_models import DefaultBaseModel
from tables.models.crew_models import Task, TemplateAgent
from tables.models.knowledge_models.collection_models import (
    DocumentContent,
    DocumentMetadata,
    SourceCollection,
)
from tables.models.knowledge_models.graphrag_models import GraphRag, GraphRagIndexConfig
from tables.models.realtime_models import ConversationRecording, RealtimeAgentChat
from tables.models.transfer_job_models import TransferJob
from tables.services.knowledge_services.document_content_storage import DocumentContentStorage
from tables.services.knowledge_services.graph_rag_service import GraphRagService
from tables.services.redis_service import RedisService
from tables.services.storage_service import get_storage_backend
from tables.services.storage_service.manager import StorageManager
from tables.services.transfer_jobs.archive_store import TransferArchiveStore

STORAGE_FILES = "storage_files"

TABLES_RESOURCE_NAMES: dict[str, str] = {
    # user cascade
    "tables.PythonCodeToolFavorite": "tool_favorites",
    "tables.McpToolFavorite": "tool_favorites",
    "ai_models.LLMModelFavorite": "llm_model_favorites",
    "tables.FlowAssistantConversation": "assistant_conversations",
    "tables.FlowAssistantMessage": "assistant_conversations",
    # org cascade -- direct
    "tables.Graph": "flow",
    "tables.Session": "sessions",
    "tables.Agent": "agents",
    "tables.Crew": "crews",
    "tables.Secret": "secrets",
    "tables.Label": "labels",
    "tables.WebhookTrigger": "webhook_triggers",
    "ai_models.LLMModel": "llm_models",
    "ai_models.LLMConfig": "llm_configs",
    "tables.SystemOneConfig": "llm_configs",
    "ai_models.EmbeddingModel": "embedding_models",
    "ai_models.EmbeddingConfig": "embedding_configs",
    "tables.PythonCodeTool": "tools",
    "tables.McpTool": "tools",
    "tables.RealtimeModel": "realtime_configs",
    "tables.RealtimeConfig": "realtime_configs",
    "tables.RealtimeTranscriptionModel": "realtime_configs",
    "tables.RealtimeTranscriptionConfig": "realtime_configs",
    "tables.OpenAIRealtimeConfig": "realtime_configs",
    "tables.ElevenLabsRealtimeConfig": "realtime_configs",
    "tables.GeminiRealtimeConfig": "realtime_configs",
    "tables.RealtimeSessionItem": "realtime_configs",
    "tables.SourceCollection": "knowledge_collections",
    "tables.DocumentMetadata": "knowledge_documents",
    "tables.DocumentContent": "knowledge_documents",
    "agents.AgentDefinition": "agent_definitions",
    "agents.Surface": "surfaces",
    "tables.RealtimeChannel": "realtime_channels",
    "tables.KeyValueTable": "key_value_tables",
    "tables.AuditFilterPreset": "audit_filter_presets",
    "tables.FlowFilterPreset": "flow_filter_presets",
    "tables.ToolFilterPreset": "tool_filter_presets",
    # org cascade -- swept (deprecated, SET_NULL-only reachable, removed by
    # TablesOrganizationDeletion.sweep, not the Collector)
    "tables.Task": "tasks",
    "tables.TemplateAgent": "template_agents",
    "tables.RealtimeAgentChat": "realtime_agent_chats",
}

# Deliberately excluded: graph-internal structure (implied by "flow"), tool
# sub-detail (implied by "tools"), and DB bookkeeping for files already
# counted via the "storage_files" external artifact. Listed so the
# coverage-guard tests can tell "known, meant to be silent" apart from
# "nobody mapped this yet".
TABLES_EXCLUDED_RESOURCE_LABELS: frozenset[str] = frozenset(
    {
        "tables.StartNode",
        "tables.EndNode",
        "tables.CrewNode",
        "tables.PythonNode",
        "tables.KnowledgeNode",
        "tables.FileExtractorNode",
        "tables.AudioTranscriptionNode",
        "tables.SubGraphNode",
        "tables.DecisionTableNode",
        "tables.WebhookTriggerNode",
        "tables.TelegramTriggerNode",
        "tables.ScheduleTriggerNode",
        "tables.ClassificationDecisionTableNode",
        "tables.KeyValueNode",
        "tables.TaskNode",
        "tables.AgentNode",
        "tables.Edge",
        "tables.GraphOrganization",
        "tables.GraphOrganizationUser",
        "tables.GraphNote",
        "tables.GraphVersion",
        "tables.GraphStorageFile",
        "tables.AgentNodeTask",
        "tables.ConditionGroup",
        "tables.Condition",
        "tables.ClassificationDecisionTablePrompt",
        "tables.ClassificationConditionGroup",
        "tables.ClassificationConditionGroupSection",
        "tables.TelegramTriggerNodeField",
        "tables.PythonCodeToolConfig",
        "tables.PythonCodeResult",
        "tables.StorageFile",
        # Short-lived export/import jobs; their archives are purged after commit.
        "tables.TransferJob",
        # The swept ConversationRecording DB row -- its audio file is already
        # counted via the "storage_files" external artifact.
        "tables.ConversationRecording",
        # Session-internal detail, implied by "sessions":
        "tables.GraphSessionMessage",
        "tables.SessionStorageFile",
        "tables.SessionWarningMessage",
        "tables.SessionTrigger",
        "tables.SessionPrincipal",
        "tables.SessionCallback",
        # A run's storage credentials; also reached through a Python code result or a
        # realtime chat, both run detail as well.
        "storage_credentials.TemporaryStorageAccount",
        "tables.AgentSessionMessage",
        "tables.TaskSessionMessage",
        "tables.UserSessionMessage",
        # FlowAssistant is a 1:1 extension of Graph, implied by "flow":
        "tables.FlowAssistant",
        # The organization's default-model settings row, not a resource of its
        # own -- the configs it points at are counted as llm_configs,
        # embedding_configs and realtime_configs:
        "ai_models.DefaultModels",
        # The organization's daily spend history, written by the spend job; a record of
        # usage, not a resource anyone manages.
        "tables.OrganizationSpend",
        # The organization's model allowlist settings row, not a resource of its own:
        "ai_models.OrganizationModelPolicy",
        "dashboard.DashboardReport",
        "dashboard.DashboardActiveTrigger",
        "dashboard.DashboardKnowledgeUsage",
        "dashboard.DashboardSessionDailyStat",
        # RAG family -- NaiveRag/GraphRag/BaseRagType and their own descendants,
        # implied by the already-mapped "knowledge_collections" (they all chain
        # back to a SourceCollection via BaseRagType.source_collection, CASCADE):
        "tables.BaseRagType",
        "tables.NaiveRag",
        "tables.NaiveRagDocumentConfig",
        "tables.NaiveRagChunk",
        "tables.NaiveRagEmbedding",
        "tables.NaiveRagPreviewChunk",
        "tables.GraphRag",
        "tables.GraphRagDocument",
        # RAG search-config sub-detail scoped to an Agent (1:1), implied by
        # "agents":
        "tables.NaiveRagSearchConfig",
        "tables.GraphRagBasicSearchConfig",
        "tables.GraphRagLocalSearchConfig",
        "tables.GraphRagGlobalSearchConfig",
        "tables.GraphRagDriftSearchConfig",
        # RAG search-config sub-detail scoped to a KnowledgeNode (graph-internal,
        # 1:1), implied by "flow":
        "tables.KnowledgeNodeNaiveRagSearchConfig",
        "tables.KnowledgeNodeGraphRagBasicSearchConfig",
        "tables.KnowledgeNodeGraphRagLocalSearchConfig",
        "tables.KnowledgeNodeGraphRagGlobalSearchConfig",
        "tables.KnowledgeNodeGraphRagDriftSearchConfig",
        # Agent/Task <-> tool/RAG M2M through-tables, implied by
        # "agents"/"tasks"/"tools":
        "tables.AgentMcpTools",
        "tables.AgentPythonCodeTools",
        "tables.AgentPythonCodeToolConfigs",
        "tables.AgentNaiveRag",
        "tables.AgentGraphRag",
        "tables.TaskMcpTools",
        "tables.TaskPythonCodeTools",
        "tables.TaskPythonCodeToolConfigs",
        # Webhook sub-detail, implied by "webhook_triggers":
        "tables.WebhookTriggerAuth",
        # RealtimeChannel sub-detail, implied by "realtime_channels":
        "tables.TwilioChannel",
        # Key-Value table rows, implied by "key_value_tables":
        "tables.KeyValueTableEntry",
        # RealtimeAgent/RealtimeAgentDefinition are 1:1 extensions of
        # Agent/AgentDefinition, implied by "agents"/"agent_definitions":
        "tables.RealtimeAgent",
        "tables.RealtimeAgentDefinition",
        # Surface sub-detail, implied by "surfaces":
        "agents.AgentDefaultSurface",
        "agents.SurfacePythonTool",
        "agents.SurfaceMcpTool",
        "agents.SurfaceStorageItem",
        "agents.SurfaceKnowledge",
        "agents.SurfaceNaiveSearchConfig",
        "agents.SurfaceGraphBasicSearchConfig",
        "agents.SurfaceGraphLocalSearchConfig",
        "agents.SurfaceGraphGlobalSearchConfig",
        "agents.SurfaceGraphDriftSearchConfig",
        # InlineSurface is an ad-hoc surface owned by a TaskNode (graph-internal),
        # implied by "flow":
        "agents.InlineSurface",
        "agents.InlineSurfacePythonTool",
        "agents.InlineSurfaceMcpTool",
        "agents.InlineSurfaceStorageItem",
        "agents.InlineSurfaceKnowledge",
        "agents.InlineSurfaceNaiveSearchConfig",
        "agents.InlineSurfaceGraphBasicSearchConfig",
        "agents.InlineSurfaceGraphLocalSearchConfig",
        "agents.InlineSurfaceGraphGlobalSearchConfig",
        "agents.InlineSurfaceGraphDriftSearchConfig",
        # AgentInlineSurface is an ad-hoc surface owned by an AgentNode
        # (graph-internal), implied by "flow":
        "agents.AgentInlineSurface",
        "agents.AgentInlineSurfacePythonTool",
        "agents.AgentInlineSurfaceMcpTool",
        "agents.AgentInlineSurfaceStorageItem",
        "agents.AgentInlineSurfaceKnowledge",
        "agents.AgentInlineSurfaceNaiveSearchConfig",
        "agents.AgentInlineSurfaceGraphBasicSearchConfig",
        "agents.AgentInlineSurfaceGraphLocalSearchConfig",
        "agents.AgentInlineSurfaceGraphGlobalSearchConfig",
        "agents.AgentInlineSurfaceGraphDriftSearchConfig",
        # A user's own guided-tour progress, a UI preference like the custom
        # shortcuts on the user row -- part of the deleted user, not a resource
        # to report:
        "tables.UserTourProgress",
        # A user's own view settings for a flow, implied by "flow":
        "tables.UserGraphViewSettings",
    }
)


def _linked_only_to(organization: Organization, *relations: str) -> Q:
    """Match rows linked to the organization through at least one relation and to no other organization through any of them."""
    linked = Q()
    linked_to_no_other_organization = Q()
    for relation in relations:
        points_at_organization = Q(**{f"{relation}__org": organization})
        linked |= points_at_organization
        linked_to_no_other_organization &= (
            Q(**{f"{relation}__isnull": True}) | points_at_organization
        )
    return linked & linked_to_no_other_organization


class TablesOrganizationDeletion:
    """Count, sweep and clean up the tables and agents data an organization delete removes beyond the Collector cascade."""

    def resource_names(self) -> dict[str, str]:
        return dict(TABLES_RESOURCE_NAMES)

    def excluded_resource_labels(self) -> frozenset[str]:
        return TABLES_EXCLUDED_RESOURCE_LABELS

    def count_external_artifacts(self, organization: Organization) -> dict[str, int]:
        """Count the MinIO objects under the organization's prefix, returning no count on a storage failure."""
        try:
            # Fail fast: the delete counts inside its transaction, holding a DB
            # connection, and a missing count only drops one line of the report.
            backend = get_storage_backend(
                organization_prefix=StorageManager.organization_prefix(organization.pk),
                fail_fast=True,
            )
            objects = backend.list_all_objects("")
        except Exception as exc:
            logger.warning(
                "TablesOrganizationDeletion storage_preview_failed org_id={org_id} error={error}",
                org_id=organization.pk,
                error=exc,
            )
            return {}
        return {STORAGE_FILES: len(objects)}

    def count(self, organization: Organization) -> OrganizationDeletionCounts:
        """Count what `sweep` would remove, plus the recording audio files it would orphan, without writing anything."""
        targets = self._sweep_querysets(organization)

        by_model: list[ModelCount] = []
        for model, queryset in (
            (Task, targets["tasks"]),
            (TemplateAgent, targets["template_agents"]),
            (RealtimeAgentChat, targets["realtime_agent_chats"]),
        ):
            count = queryset.count()
            if count:
                by_model.append(ModelCount(model=model._meta.label, count=count))

        collection_ids = list(targets["collections"].values_list("pk", flat=True))
        if collection_ids:
            by_model.append(
                ModelCount(model=SourceCollection._meta.label, count=len(collection_ids))
            )

        document_queryset = DocumentMetadata.all_objects.filter(
            source_collection_id__in=collection_ids
        )
        document_count = document_queryset.count()
        if document_count:
            by_model.append(ModelCount(model=DocumentMetadata._meta.label, count=document_count))

        # Predict which DocumentContent rows become unreferenced once the
        # sweep removes this organization's own DocumentMetadata, by excluding
        # rather than deleting those rows.
        content_ids = list(
            document_queryset.exclude(document_content__isnull=True)
            .values_list("document_content_id", flat=True)
            .distinct()
        )
        unreferenced_count = 0
        if content_ids:
            referenced_elsewhere = set(
                DocumentMetadata.all_objects.filter(document_content_id__in=content_ids)
                .exclude(source_collection_id__in=collection_ids)
                .values_list("document_content_id", flat=True)
                .distinct()
            )
            unreferenced_count = len(set(content_ids) - referenced_elsewhere)
        if unreferenced_count:
            by_model.append(ModelCount(model=DocumentContent._meta.label, count=unreferenced_count))

        recording_count = ConversationRecording.objects.filter(
            rt_agent_chat__in=targets["realtime_agent_chats"]
        ).count()
        if recording_count:
            by_model.append(
                ModelCount(model=ConversationRecording._meta.label, count=recording_count)
            )

        return OrganizationDeletionCounts(
            by_model=by_model, external_counts={STORAGE_FILES: recording_count}
        )

    def sweep(self, organization: Organization) -> PostCommitCleanup:
        """Purge the organization's stored files, then hard-delete its knowledge collections, their now-unreferenced content and its deprecated linked rows.

        The purge runs inside the delete's transaction, before any row goes, so a
        purge that fails refuses the whole delete: the organization and its data
        stay, and the admin repeats the delete once storage is back. If the purge
        succeeds but the transaction then rolls back (a later sweep, the cascade or
        the commit fails), the organization survives without its files; its file
        rows point at missing keys. Repeating the delete finishes it, because
        purging an empty prefix and deleting a missing file both succeed.

        The cost: the delete calls this while it holds FOR UPDATE on every active
        organization row, so the purge's network round trips (one listing and one
        DeleteObjects per thousand objects) are spent under those locks. Any write
        that locks or references an organization row, in every organization, waits
        until the purge ends. A failing store is bounded: the purge uses a fail-fast
        storage client (one attempt per request, 2 s to connect, 15 s without a byte
        from the store), so a dead or silent store refuses the delete within seconds
        instead of after botocore's retries. A slow but working store is not bounded:
        the read timeout applies per socket read, not per request, so a store that
        keeps sending data, or a large prefix needing many requests, keeps the locks
        for as long as the whole purge takes. The recordings are deleted from the
        local disk (`default` is a FileSystemStorage), without network calls.

        Stored document files no document refers to any more are deleted after commit;
        a failure there is only logged, since no row points at them.

        Raises:
            OrganizationStoragePurgeError: The prefix or a recording could not be deleted.
        """
        targets = self._sweep_querysets(organization)
        # Captured now: the Collector delete that follows clears organization.pk.
        organization_id = organization.pk
        storage_prefix = StorageManager.organization_prefix(organization_id)

        recording_files = [
            name
            for name in ConversationRecording.objects.filter(
                rt_agent_chat__in=targets["realtime_agent_chats"]
            ).values_list("file", flat=True)
            if name
        ]
        self._purge_storage(storage_prefix, recording_files)

        collection_ids = list(targets["collections"].values_list("pk", flat=True))
        content_ids = list(
            DocumentMetadata.all_objects.filter(source_collection_id__in=collection_ids)
            .exclude(document_content__isnull=True)
            .values_list("document_content_id", flat=True)
            .distinct()
        )

        # GraphRAG index files live under graphrag/rag_<id>/, outside the org's
        # prefix, and are keyed by an id that goes with the collections. The
        # index configs are a forward link the Collector doesn't follow.
        # all_objects: a binned collection's GraphRAGs are binned with it.
        graph_rags = GraphRag.all_objects.filter(
            base_rag_type__source_collection_id__in=collection_ids
        )
        graph_rag_ids = list(graph_rags.values_list("graph_rag_id", flat=True))
        index_config_ids = list(
            graph_rags.exclude(index_config__isnull=True).values_list("index_config_id", flat=True)
        )

        # A bulk QuerySet.delete() bypasses SoftDeleteMixin.delete(), so this
        # hard-deletes instead of using the recycle bin: a permanently
        # deleted organization must not leave its knowledge content behind.
        targets["collections"].delete()
        GraphRagIndexConfig.objects.filter(pk__in=index_config_ids).delete()

        unreferenced_object_keys = DocumentContentStorage.delete_unreferenced_rows(content_ids)

        targets["tasks"].delete()
        targets["template_agents"].delete()
        # Each cascaded ConversationRecording also sends post_delete, whose receiver deletes
        # its file after commit; `_purge_storage` has removed it already, which it tolerates.
        targets["realtime_agent_chats"].delete()

        # Transfer archives live outside the org's prefix, keyed by job: the job
        # rows go with the cascade, so their ids are captured now. A failed
        # archive delete is retried by the transfer-job sweep, which removes
        # archives whose job row is gone.
        transfer_job_ids = list(
            TransferJob.objects.filter(org=organization).values_list("id", flat=True)
        )

        def clean_up_after_commit() -> None:
            # The cascade nulls Default* singleton FKs with a raw UPDATE, which
            # the process-level cache in DefaultBaseModel.save() never sees.
            DefaultBaseModel._load_cache.clear()
            self._purge_late_writes(storage_prefix)
            DocumentContentStorage.delete(unreferenced_object_keys)
            self._clean_up_transfer_archives(transfer_job_ids)
            self._clean_up_graph_rag_indexes(graph_rag_ids)
            self._clean_up_spend_limits(organization_id)

        return clean_up_after_commit

    @staticmethod
    def _sweep_querysets(organization: Organization) -> dict[str, QuerySet]:
        """Return the querysets `count` and `sweep` both enumerate, so the two can never disagree."""
        # all_objects, not the soft-delete-filtered objects: a collection
        # soft-deleted before this delete started must still be swept, or its
        # DocumentContent survives as an orphan.
        return {
            "collections": SourceCollection.all_objects.filter(org=organization),
            "tasks": Task.objects.filter(_linked_only_to(organization, "crew", "agent")),
            "template_agents": TemplateAgent.objects.filter(
                _linked_only_to(organization, "llm_config", "fcm_llm_config")
            ),
            "realtime_agent_chats": RealtimeAgentChat.objects.filter(
                _linked_only_to(organization, "openai_config", "elevenlabs_config", "gemini_config")
            ),
        }

    @staticmethod
    def _clean_up_transfer_archives(transfer_job_ids: list) -> None:
        """Delete the archives of the organization's transfer jobs, logging rather than raising."""
        store = TransferArchiveStore()
        for job_id in transfer_job_ids:
            try:
                store.delete_job(job_id)
            except Exception as exc:
                logger.error(
                    "TablesOrganizationDeletion transfer_archive_cleanup_failed job_id={job_id} "
                    "error={error}",
                    job_id=job_id,
                    error=exc,
                )

    @staticmethod
    def _clean_up_graph_rag_indexes(graph_rag_ids: list[int]) -> None:
        """Delete the knowledge service's index files of the organization's GraphRAGs, logging rather than raising."""
        if not graph_rag_ids:
            return
        try:
            GraphRagService.delete_indexes(graph_rag_ids)
        except Exception as exc:
            logger.error(
                "TablesOrganizationDeletion graph_rag_index_cleanup_failed "
                "graph_rag_ids={graph_rag_ids} error={error}",
                graph_rag_ids=graph_rag_ids,
                error=exc,
            )

    @staticmethod
    def _clean_up_spend_limits(organization_id: int) -> None:
        """Delete the organization's spend limits copied to Redis, logging rather than raising."""
        try:
            RedisService().redis_client.delete(org_spend_limits_key(organization_id))
        except RedisError as exc:
            logger.error(
                "TablesOrganizationDeletion spend_limits_cleanup_failed org_id={org_id} "
                "error={error}",
                org_id=organization_id,
                error=exc,
            )

    @staticmethod
    def _purge_storage(storage_prefix: str, recording_files: list[str]) -> None:
        """Delete everything under the organization's prefix and its recording files, raising if any of it stays."""
        try:
            # Fail fast: the caller holds FOR UPDATE on every organization row.
            backend = get_storage_backend(organization_prefix=storage_prefix, fail_fast=True)
            backend.delete_prefix("")
            for name in recording_files:
                default_storage.delete(name)
        # Broad on purpose: the S3 client, the DeleteObjects error check and the
        # file storage each raise their own types, and every one of them means
        # files would outlive the organization. Nothing is swallowed.
        except Exception as exc:
            logger.error(
                "TablesOrganizationDeletion storage_purge_failed prefix={prefix} error={error}",
                prefix=storage_prefix,
                error=exc,
            )
            raise OrganizationStoragePurgeError() from exc

    @staticmethod
    def _purge_late_writes(storage_prefix: str) -> None:
        """Delete objects written under the organization's prefix after the in-transaction purge, logging rather than raising."""
        # Agent writes take no lock on the organization row, and the
        # organization's storage credentials are revoked only after commit, so an
        # object can land under the prefix between the purge in `sweep` and the
        # commit. The delete has committed by now, so a failure here can only be
        # logged.
        try:
            get_storage_backend(organization_prefix=storage_prefix).delete_prefix("")
        except Exception as exc:
            logger.error(
                "TablesOrganizationDeletion late_write_purge_failed prefix={prefix} error={error}",
                prefix=storage_prefix,
                error=exc,
            )
