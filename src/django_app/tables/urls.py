from ai_models.views.default_config import DefaultModelsAPIView
from ai_models.views.model_view_sets import (
    EmbeddingConfigReadWriteViewSet,
    EmbeddingModelReadWriteViewSet,
    LLMConfigReadWriteViewSet,
    LLMModelReadWriteViewSet,
    ProviderReadWriteViewSet,
)
from django.conf import settings
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from tables.views.dashboard_views import (
    DashboardActiveTriggersView,
    DashboardFlowsView,
    DashboardLiveView,
    DashboardReportView,
    DashboardSourcesView,
    DashboardStatsView,
)
from tables.views.execution_timeout_limits_views import ExecutionTimeoutLimitsAPIView
from tables.views.flow_assistant_views import (
    FlowAssistantAuditView,
    FlowAssistantCancelView,
    FlowAssistantConfigView,
    FlowAssistantConversationsView,
    FlowAssistantConversationView,
    FlowAssistantSendMessageView,
    FlowAssistantStreamView,
)
from tables.views.key_value_runtime_views import KeyValueRuntimeAPIView
from tables.views.knowledge_views.collection_management_views import (
    SourceCollectionViewSet,
)
from tables.views.knowledge_views.document_management_views import (
    CollectionDocumentsViewSet,
    DocumentManagementViewSet,
    DocumentViewSet,
)
from tables.views.knowledge_views.graph_rag_views import (
    GraphRagViewSet,
)
from tables.views.knowledge_views.naive_rag_views import (
    CancelNaiveRagDocumentChunkingView,
    NaiveRagChunkPreviewView,
    NaiveRagChunkSearchView,
    NaiveRagChunkViewSet,
    NaiveRagDocumentConfigViewSet,
    NaiveRagPreviewChunkBulkByIdsView,
    NaiveRagViewSet,
    ProcessNaiveRagDocumentChunkingView,
)
from tables.views.knowledge_views.search_config_views import (
    GraphRagSuggestParamsView,
    NaiveRagSuggestParamsView,
)
from tables.views.model_view_sets import (
    AgentLabelViewSet,
    AgentNodeTaskViewSet,
    AgentNodeViewSet,
    AudioTranscriptionNodeViewSet,
    AuditFilterPresetViewSet,
    ClassificationDecisionTableNodeModelViewSet,
    ConversationRecordingViewSet,
    DecisionTableNodeModelViewSet,
    EdgeViewSet,
    ElevenLabsRealtimeConfigViewSet,
    EndNodeModelViewSet,
    FileExtractorNodeViewSet,
    FlowFilterPresetViewSet,
    GeminiRealtimeConfigViewSet,
    GraphLightViewSet,
    GraphNoteViewSet,
    GraphOrganizationUserViewSet,
    GraphOrganizationViewSet,
    GraphSessionMessageReadOnlyViewSet,
    GraphVersionViewSet,
    GraphViewSet,
    KeyValueTableEntryViewSet,
    KeyValueTableViewSet,
    KnowledgeNodeViewSet,
    LabelViewSet,
    McpToolViewSet,
    OpenAIRealtimeConfigViewSet,
    PythonCodeResultReadViewSet,
    PythonCodeToolConfigViewSet,
    PythonCodeToolViewSet,
    PythonNodeViewSet,
    RealtimeAgentChatViewSet,
    RealtimeAgentDefinitionViewSet,
    RealtimeChannelViewSet,
    RealtimeConfigModelViewSet,
    RealtimeModelViewSet,
    RealtimeSessionItemViewSet,
    RealtimeTranscriptionConfigModelViewSet,
    RealtimeTranscriptionModelViewSet,
    RealtimeVoicesView,
    ScheduleTriggerNodeViewSet,
    SecretViewSet,
    StartNodeModelViewSet,
    SubGraphNodeModelViewSet,
    SystemOneConfigReadWriteViewSet,
    TaskNodeViewSet,
    TelegramTriggerNodeViewSet,
    ToolFilterPresetViewSet,
    ToolLabelViewSet,
    TwilioChannelViewSet,
    TwilioConfigureWebhookView,
    WebhookTriggerNodeViewSet,
    WebhookTriggerViewSet,
)
from tables.views.recycle_bin_views import RecycleBinEmptyView, RecycleBinSettingsView
from tables.views.sse_views import RunSessionSSEView
from tables.views.storage_views import StorageAPIView
from tables.views.transfer_job_views import TransferJobViewSet
from tables.views.views import (
    CancelRagIndexingView,
    GetUpdates,
    InitRealtimeAPIView,
    NotifyEmailView,
    ProcessRagIndexingEstimateView,
    ProcessRagIndexingView,
    PythonNodeLastTestInputView,
    QuickstartApplyView,
    QuickstartView,
    RunPythonCodeAPIView,
    RunSession,
    SessionTestRunView,
    SessionViewSet,
    StopSession,
    TelegramTriggerNodeAvailableFieldsView,
)

router = DefaultRouter()
router.register(r"providers", ProviderReadWriteViewSet)
router.register(r"llm-models", LLMModelReadWriteViewSet)
router.register(r"llm-configs", LLMConfigReadWriteViewSet)
router.register(r"system-one-configs", SystemOneConfigReadWriteViewSet)
router.register(r"embedding-models", EmbeddingModelReadWriteViewSet)
router.register(r"embedding-configs", EmbeddingConfigReadWriteViewSet)
# DEPRECATED: agents/crews/tasks routes are deprecated. Use agentnodes/tasknodes instead.
router.register(r"python-code-tool", PythonCodeToolViewSet)
router.register(r"python-code-result", PythonCodeResultReadViewSet, basename="python-code-result")
router.register(r"source-collections", SourceCollectionViewSet, basename="sourcecollection")

router.register(r"documents", DocumentViewSet, basename="document")
collection_documents_viewset = CollectionDocumentsViewSet.as_view({"get": "list"})

# Graphs
router.register(r"graphs", GraphViewSet, basename="graphs")
# DEPRECATED: crewnodes route is deprecated. Use agentnodes/tasknodes instead.
router.register(r"pythonnodes", PythonNodeViewSet)
router.register(r"file-extractor-nodes", FileExtractorNodeViewSet)
router.register(r"knowledge-nodes", KnowledgeNodeViewSet)
router.register(r"audio-transcription-nodes", AudioTranscriptionNodeViewSet)
router.register(r"startnodes", StartNodeModelViewSet)
router.register(r"endnodes", EndNodeModelViewSet)
router.register(r"subgraph-nodes", SubGraphNodeModelViewSet)
router.register(r"tasknodes", TaskNodeViewSet)
router.register(r"agentnodes", AgentNodeViewSet)
router.register(r"agentnodetasks", AgentNodeTaskViewSet)

router.register(r"edges", EdgeViewSet)
router.register(r"graph-session-messages", GraphSessionMessageReadOnlyViewSet)

router.register(r"graph-light", GraphLightViewSet, basename="graphs-light")
router.register(r"graph-versions", GraphVersionViewSet, basename="graph-versions")

router.register(r"realtime-models", RealtimeModelViewSet)
router.register(r"realtime-model-configs", RealtimeConfigModelViewSet)
router.register(r"realtime-transcription-models", RealtimeTranscriptionModelViewSet)
router.register(r"realtime-transcription-model-configs", RealtimeTranscriptionConfigModelViewSet)
router.register(r"realtime-session-items", RealtimeSessionItemViewSet)
router.register(r"realtime-agent-definitions", RealtimeAgentDefinitionViewSet)
router.register(r"realtime-agent-chats", RealtimeAgentChatViewSet)
router.register(r"openai-realtime-configs", OpenAIRealtimeConfigViewSet)
router.register(r"elevenlabs-realtime-configs", ElevenLabsRealtimeConfigViewSet)
router.register(r"gemini-realtime-configs", GeminiRealtimeConfigViewSet)
router.register(r"realtime-channels", RealtimeChannelViewSet)
router.register(r"twilio-channels", TwilioChannelViewSet)
router.register(r"conversation-recordings", ConversationRecordingViewSet)

router.register(r"decision-table-node", DecisionTableNodeModelViewSet)
router.register(r"classification-decision-table-node", ClassificationDecisionTableNodeModelViewSet)

router.register(r"sessions", SessionViewSet, basename="session")
router.register(r"mcp-tools", McpToolViewSet)
router.register(r"graph-organizations", GraphOrganizationViewSet)
router.register(r"graph-organization-users", GraphOrganizationUserViewSet)
router.register(r"naive-rag-document-chunks", NaiveRagChunkViewSet)
router.register(r"webhook-trigger-nodes", WebhookTriggerNodeViewSet)
router.register(r"webhook-triggers", WebhookTriggerViewSet)
router.register(r"telegram-trigger-nodes", TelegramTriggerNodeViewSet)
router.register(r"python-code-tool-configs", PythonCodeToolConfigViewSet)
router.register(r"graph-notes", GraphNoteViewSet)
router.register(r"schedule-trigger-nodes", ScheduleTriggerNodeViewSet)

router.register(r"labels", LabelViewSet)
router.register(r"audit-filter-presets", AuditFilterPresetViewSet)
router.register(r"flow-filter-presets", FlowFilterPresetViewSet)
router.register(r"tool-filter-presets", ToolFilterPresetViewSet)
router.register(r"tool-labels", ToolLabelViewSet, basename="tool-label")
router.register(r"agent-labels", AgentLabelViewSet, basename="agent-label")
router.register(r"secrets", SecretViewSet)
router.register(r"key-value-tables", KeyValueTableViewSet, basename="key-value-tables")
router.register(
    r"key-value-table-entries", KeyValueTableEntryViewSet, basename="key-value-table-entries"
)
router.register(r"storage", StorageAPIView, basename="storage")
router.register(r"transfer-jobs", TransferJobViewSet, basename="transfer-jobs")

urlpatterns = [
    path(
        "documents/bulk-delete/",
        DocumentManagementViewSet.as_view({"post": "bulk_delete"}),
        name="document-bulk-delete",
    ),
    path("", include(router.urls)),
    path("run-session/", RunSession.as_view(), name="run-session"),
    path("run-session/test/", SessionTestRunView.as_view(), name="run-session-test"),
    path(
        "sessions/<int:session_id>/get-updates/",
        GetUpdates.as_view(),
        name="get-updates",
    ),
    path("sessions/<int:session_id>/stop/", StopSession.as_view(), name="stop-session"),
    path("notify/email/", NotifyEmailView.as_view(), name="notify-email"),
    path(
        "run-python-code/",
        RunPythonCodeAPIView.as_view(),
        name="run-python-code",
    ),
    path(
        "pythonnodes/<int:pk>/last-session-input/",
        PythonNodeLastTestInputView.as_view(),
        name="python-node-last-session-input",
    ),
    path(
        "init-realtime/",
        InitRealtimeAPIView.as_view(),
        name="init-realtime",
    ),
    *[
        path(
            f"internal/sessions/<int:session_id>/key-value-tables/<int:table_id>/{operation}/",
            KeyValueRuntimeAPIView.as_view(),
            {"operation": operation},
            name=f"key-value-runtime-{operation}",
        )
        for operation in ("read", "write", "delete")
    ],
    path("default-models/", DefaultModelsAPIView.as_view(), name="default_models"),
    path(
        "execution-timeout-limits/",
        ExecutionTimeoutLimitsAPIView.as_view(),
        name="execution_timeout_limits",
    ),
    path("quickstart/apply/", QuickstartApplyView.as_view(), name="quickstart_apply"),
    path("quickstart/", QuickstartView.as_view(), name="quickstart"),
    path(
        "recycle-bin/settings/",
        RecycleBinSettingsView.as_view(),
        name="recycle-bin-settings",
    ),
    path("recycle-bin/empty/", RecycleBinEmptyView.as_view(), name="recycle-bin-empty"),
    path(
        "run-session/subscribe/<int:session_id>/",
        RunSessionSSEView.as_view(),
        name="run-session-subscribe",
    ),
    # Chunking preview endpoints
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/<int:document_config_id>/process-chunking/",
        ProcessNaiveRagDocumentChunkingView.as_view(),
        name="process-document-chunking",
    ),
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/<int:document_config_id>/process-chunking/cancel/",
        CancelNaiveRagDocumentChunkingView.as_view(),
        name="cancel-document-chunking",
    ),
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/<int:document_config_id>/chunks/search/",
        NaiveRagChunkSearchView.as_view(),
        name="naive-rag-chunks-search",
    ),
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/<int:document_config_id>/chunks/by-ids/",
        NaiveRagPreviewChunkBulkByIdsView.as_view(),
        name="naive-rag-chunks-by-ids",
    ),
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/<int:document_config_id>/chunks/",
        NaiveRagChunkPreviewView.as_view(),
        name="naive-rag-chunks-preview",
    ),
    path(
        "process-rag-indexing/",
        ProcessRagIndexingView.as_view(),
        name="process-rag-indexing",
    ),
    path(
        "process-rag-indexing/estimate/",
        ProcessRagIndexingEstimateView.as_view(),
        name="process-rag-indexing-estimate",
    ),
    path(
        "process-rag-indexing/<str:rag_type>/<int:rag_id>/cancel/",
        CancelRagIndexingView.as_view(),
        name="cancel-rag-indexing",
    ),
    path(
        "documents/source-collection/<str:collection_id>/upload/",
        DocumentManagementViewSet.as_view({"post": "upload_documents"}),
        name="document-upload",
    ),
    path(
        "documents/source-collection/<str:collection_id>/from-storage/",
        DocumentManagementViewSet.as_view({"post": "import_from_storage"}),
        name="document-import-from-storage",
    ),
    path(
        "source-collections/<str:collection_id>/documents/",
        collection_documents_viewset,
        name="collection-documents",
    ),
    # NaiveRag endpoints
    path(
        "naive-rag/collections/<str:collection_id>/naive-rag/",
        NaiveRagViewSet.as_view({"post": "create_or_update", "get": "get_by_collection"}),
        name="naive-rag-collection",
    ),
    path(
        "naive-rag/<int:pk>/",
        NaiveRagViewSet.as_view({"get": "retrieve", "delete": "destroy"}),
        name="naive-rag-detail",
    ),
    path(
        "naive-rag/<int:naive_rag_id>/document-configs/initialize/",
        NaiveRagViewSet.as_view({"post": "initialize_configs"}),
        name="naive-rag-initialize-configs",
    ),
    path(
        "naive-rag/<str:naive_rag_id>/document-configs/",
        NaiveRagDocumentConfigViewSet.as_view({"get": "list_configs"}),
        name="document-config-list",
    ),
    path(
        "naive-rag/<str:naive_rag_id>/document-configs/<int:pk>/",
        NaiveRagDocumentConfigViewSet.as_view(
            {"get": "retrieve", "put": "update", "delete": "destroy"}
        ),
        name="document-config-detail",
    ),
    path(
        "naive-rag/<str:naive_rag_id>/document-configs/bulk-update/",
        NaiveRagDocumentConfigViewSet.as_view({"put": "bulk_update"}),
        name="document-config-bulk-update",
    ),
    path(
        "naive-rag/<str:naive_rag_id>/document-configs/bulk-delete/",
        NaiveRagDocumentConfigViewSet.as_view({"post": "bulk_delete"}),
        name="document-config-bulk-delete",
    ),
    # GraphRag endpoints
    path(
        "graph-rag/collections/<str:collection_id>/graph-rag/",
        GraphRagViewSet.as_view({"post": "create_or_update", "get": "get_by_collection"}),
        name="graph-rag-collection",
    ),
    path(
        "graph-rag/<int:pk>/",
        GraphRagViewSet.as_view({"get": "retrieve", "delete": "destroy"}),
        name="graph-rag-detail",
    ),
    path(
        "graph-rag/<int:pk>/index-config/",
        GraphRagViewSet.as_view({"put": "update_index_config"}),
        name="graph-rag-index-config",
    ),
    path(
        "graph-rag/<int:pk>/documents/bulk-delete/",
        GraphRagViewSet.as_view({"post": "remove_documents"}),
        name="graph-rag-documents-bulk-delete",
    ),
    path(
        "graph-rag/<int:pk>/documents/<int:document_id>/",
        GraphRagViewSet.as_view({"delete": "delete_document"}),
        name="graph-rag-document-delete",
    ),
    path(
        "graph-rag/<int:pk>/documents/list/",
        GraphRagViewSet.as_view({"get": "list_documents"}),
        name="graph-rag-documents-list",
    ),
    path(
        "graph-rag/<int:pk>/documents/initialize/",
        GraphRagViewSet.as_view({"post": "initialize_documents"}),
        name="graph-rag-documents-initialize",
    ),
    path(
        "graph-rag/<int:pk>/visualization/",
        GraphRagViewSet.as_view({"get": "visualization"}),
        name="graph-rag-visualization",
    ),
    path(
        "graph-rag/<int:pk>/entity/<str:entity_id>/",
        GraphRagViewSet.as_view({"get": "entity_detail"}),
        name="graph-rag-entity-detail",
    ),
    path(
        "graph-rag/<int:pk>/relationship/<str:relationship_id>/",
        GraphRagViewSet.as_view({"get": "relationship_detail"}),
        name="graph-rag-relationship-detail",
    ),
    path(
        "graph-rag/<int:pk>/table-summary/",
        GraphRagViewSet.as_view({"get": "table_summary"}),
        name="graph-rag-table-summary",
    ),
    path(
        "graph-rag/table-link-pairs/",
        GraphRagViewSet.as_view({"get": "table_link_pairs"}),
        name="graph-rag-table-link-pairs",
    ),
    path(
        "graph-rag/<int:pk>/tables/<str:table_name>/",
        GraphRagViewSet.as_view({"get": "table_data"}),
        name="graph-rag-table-data",
    ),
    path(
        "telegram-trigger-available-fields/",
        TelegramTriggerNodeAvailableFieldsView.as_view(),
        name="telegram-trigger-available-fields",
    ),
    path(
        "realtime-voices/",
        RealtimeVoicesView.as_view(),
        name="realtime-voices",
    ),
    path(
        "twilio/configure-webhook/",
        TwilioConfigureWebhookView.as_view(),
        name="twilio-configure-webhook",
    ),
    path(
        "naive-rag/suggest-search-params/",
        NaiveRagSuggestParamsView.as_view(),
        name="naive-rag-suggest-search-params",
    ),
    path(
        "graph-rag/suggest-search-params/",
        GraphRagSuggestParamsView.as_view(),
        name="graph-rag-suggest-search-params",
    ),
    # Flow Assistant endpoints
    path(
        "flow-assistants/audit/conversations/",
        FlowAssistantAuditView.as_view(),
        name="flow-assistant-audit-conversations",
    ),
    path(
        "flow-assistants/<int:graph_id>/",
        FlowAssistantConfigView.as_view(),
        name="flow-assistant-config",
    ),
    path(
        "flow-assistants/<int:graph_id>/conversations/",
        FlowAssistantConversationsView.as_view(),
        name="flow-assistant-conversations",
    ),
    path(
        "flow-assistants/<int:graph_id>/conversations/<int:conversation_id>/",
        FlowAssistantConversationView.as_view(),
        name="flow-assistant-conversation",
    ),
    path(
        "flow-assistants/<int:graph_id>/conversations/<int:conversation_id>/messages/",
        FlowAssistantSendMessageView.as_view(),
        name="flow-assistant-send-message",
    ),
    path(
        "flow-assistants/<int:graph_id>/conversations/<int:conversation_id>/stream/",
        FlowAssistantStreamView.as_view(),
        name="flow-assistant-stream",
    ),
    path(
        "flow-assistants/<int:graph_id>/conversations/<int:conversation_id>/cancel/",
        FlowAssistantCancelView.as_view(),
        name="flow-assistant-cancel",
    ),
]

dashboard_urlpatterns = [
    path(
        "dashboard/report/",
        DashboardReportView.as_view({"get": "list"}),
        name="dashboard-report",
    ),
    path(
        "dashboard/stats/",
        DashboardStatsView.as_view({"get": "list"}),
        name="dashboard-stats",
    ),
    path(
        "dashboard/live/",
        DashboardLiveView.as_view({"get": "list"}),
        name="dashboard-live",
    ),
    path(
        "dashboard/active-triggers/",
        DashboardActiveTriggersView.as_view({"get": "list"}),
        name="dashboard-active-triggers",
    ),
    path(
        "dashboard/flows/",
        DashboardFlowsView.as_view({"get": "list"}),
        name="dashboard-flows",
    ),
    path(
        "dashboard/sources/",
        DashboardSourcesView.as_view({"get": "list"}),
        name="dashboard-sources",
    ),
]

if settings.DASHBOARD_ENABLED:
    urlpatterns += dashboard_urlpatterns
