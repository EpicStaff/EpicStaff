import math
import uuid
from dataclasses import asdict

from agents.models.surface_models import Surface
from agents.serializers.surface_serializers import SurfaceReadSerializer
from agents.services.node_surface_service import NodeSurfaceService
from agents.services.tool_connection_impact_service import ToolConnectionImpactService
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import NOT_PROVIDED, Count, Exists, F, Model, OuterRef, Prefetch, Q, Value
from django.db.models.functions import Lower
from django.utils import timezone
from django_filters import rest_framework as filters
from django_filters.rest_framework import (
    DjangoFilterBackend,
    FilterSet,
    NumberFilter,
)
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiParameter,
    OpenApiResponse,
    extend_schema,
    extend_schema_view,
    inline_serializer,
)
from rbac.access.action_map import CONTENT_FOLLOWS_ROOT_ACTION_MAP, DEFAULT_ACTION_MAP
from rbac.access.asserts import assert_org_permission
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from rbac.access.gates import (
    DenyPersonalAndSystemApiKeys,
    DenyPluginCredential,
    HasOrgPermission,
    IsSystemApiKeyAuthenticated,
)
from rbac.access.resolver import PermissionResolver
from rbac.authorship import (
    LAST_EDIT_TRACKER_CONTEXT_KEY,
    LastEditDestroyViewSetMixin,
    LastEditTracker,
    authorship_prefetches,
    record_last_edit,
    resolve_author,
)
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import (
    EntityPermissionQuerysetMixin,
    _OptionalOwnerEntityPermissionMixin,
)
from rbac.scoping.fields import resolve_active_org_id
from rbac.scoping.mixins import (
    BuiltInWriteProtectedMixin,
    OrgScopedChildViewSetMixin,
    OrgScopedHybridViewSetMixin,
    OrgScopedViewSetMixin,
)
from rest_framework import (
    filters as drf_filters,
)
from rest_framework import (
    generics,
    mixins,
    serializers,
    status,
    viewsets,
)
from rest_framework.decorators import action
from rest_framework.exceptions import (
    ValidationError as DRFValidationError,
)
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.viewsets import ModelViewSet, ReadOnlyModelViewSet
from src.shared.models import UserAction
from storage_credentials.services.session_credential_service import session_credential_service
from tables.constants.decision_table_constants import (
    CONDITION_GROUP_INPUT_FIELDS,
    CONDITION_INPUT_FIELDS,
)
from tables.exceptions import (
    BuiltInToolCopyRequiresVenvCreateError,
    BulkSaveValidationError,
    ClassificationDecisionTableNodeNotFoundError,
    ToolUpdateBreaksConnectionsError,
)
from tables.filters import (
    KeyValueTableEntryOrderingFilter,
    LabelFilterBackend,
    McpToolFilter,
    PythonCodeToolFilter,
    WebhookTriggerFilter,
    _FlowContentFilterBackend,
    _item_id_filter,
)
from tables.graph_collab.notifications import GraphEditNotifier
from tables.graph_versioning.serializers import (
    GraphVersionCreateSerializer,
    GraphVersionPreviewResponseSerializer,
    GraphVersionReadSerializer,
    GraphVersionUpdateSerializer,
    RestoreVersionInputSerializer,
)
from tables.graph_versioning.services import GraphVersioningService
from tables.import_export.enums import EntityType
from tables.import_export.registry import entity_registry
from tables.import_export.services.import_service import ImportSettings
from tables.import_export.services.partial_import_service import PartialImportService
from tables.models import (
    AgentNode,
    AgentNodeTask,
    AudioTranscriptionNode,
    Edge,
    FileExtractorNode,
    Graph,
    GraphSessionMessage,
    GraphVersion,
    KeyValueNode,
    KeyValueTable,
    KeyValueTableEntry,
    PythonCodeResult,
    PythonCodeTool,
    PythonNode,
    RealtimeModel,
    Secret,
    Session,
    StartNode,
    SubGraphNode,
    TaskNode,
    TransferJob,
)
from tables.models.audit_filter_preset_models import (
    AUDIT_PRESET_DOMAIN_RESOURCE_TYPES,
    AuditFilterPreset,
    AuditPresetDomain,
)
from tables.models.favorite_models import McpToolFavorite, PythonCodeToolFavorite
from tables.models.flow_filter_preset_models import FlowFilterPreset
from tables.models.graph_models import (
    ClassificationDecisionTableNode,
    Condition,
    ConditionGroup,
    DecisionTableNode,
    EndNode,
    GraphNote,
    GraphOrganization,
    GraphOrganizationUser,
    KnowledgeNode,
    ScheduleTriggerNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.label_models import Label
from tables.models.llm_models import (
    RealtimeConfig,
    RealtimeTranscriptionConfig,
    RealtimeTranscriptionModel,
    SystemOneConfig,
)
from tables.models.mcp_models import McpTool
from tables.models.python_models import PythonCodeToolConfig, linked_secrets_prefetch
from tables.models.realtime_models import (
    ConversationRecording,
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
    RealtimeSessionItem,
)
from tables.models.tool_filter_preset_models import ToolFilterPreset
from tables.models.webhook_models import (
    RealtimeChannel,
    TwilioChannel,
    WebhookTrigger,
)
from tables.serializers.base_serializers import WebhookTriggerNestedSerializer
from tables.serializers.cdt_explain_serializers import (
    CdtExplainRequestSerializer,
    CdtExplainResponseSerializer,
    CdtExplanationsSaveRequestSerializer,
    CdtExplanationsSaveResponseSerializer,
)
from tables.serializers.graph_bulk_save_serializers import GraphBulkSaveInputSerializer
from tables.serializers.model_serializers import (
    AgentNodeSerializer,
    AgentNodeTaskSerializer,
    AudioTranscriptionNodeSerializer,
    AuditFilterPresetCopySerializer,
    AuditFilterPresetImportFileSerializer,
    AuditFilterPresetSerializer,
    ClassificationDecisionTableNodeSerializer,
    ConversationRecordingSerializer,
    DecisionTableNodeSerializer,
    EdgeSerializer,
    ElevenLabsRealtimeConfigSerializer,
    EndNodeSerializer,
    FileExtractorNodeSerializer,
    FlowFilterPresetSerializer,
    GeminiRealtimeConfigSerializer,
    GraphLightSerializer,
    GraphNoteSerializer,
    GraphOrganizationSerializer,
    GraphOrganizationUserSerializer,
    GraphSerializer,
    GraphSessionMessageSerializer,
    KnowledgeNodeReadSerializer,
    KnowledgeNodeWriteSerializer,
    LabelSerializer,
    McpToolSerializer,
    OpenAIRealtimeConfigSerializer,
    PythonCodeResultSerializer,
    PythonCodeToolConfigSerializer,
    PythonCodeToolSerializer,
    PythonNodeSerializer,
    RealtimeAgentChatSerializer,
    RealtimeAgentDefinitionSerializer,
    RealtimeChannelInternalSerializer,
    RealtimeChannelSerializer,
    RealtimeConfigSerializer,
    RealtimeModelSerializer,
    RealtimeSessionItemSerializer,
    RealtimeTranscriptionConfigSerializer,
    RealtimeTranscriptionModelSerializer,
    ScheduleTriggerNodeSerializer,
    SecretSerializer,
    SecretValueSerializer,
    StartNodeSerializer,
    SubGraphNodeSerializer,
    TaskNodeSerializer,
    TelegramTriggerNodeReadSerializer,
    TelegramTriggerNodeSerializer,
    TelegramWebhookInfoSerializer,
    ToolFilterPresetSerializer,
    TwilioChannelSerializer,
    WebhookTriggerFlowsSerializer,
    WebhookTriggerNodeReadSerializer,
    WebhookTriggerNodeSerializer,
)
from tables.serializers.model_serializers.key_value_serializers import (
    KeyValueKeysSerializer,
    KeyValueTableEntryListSerializer,
    KeyValueTableEntrySerializer,
    KeyValueTableSerializer,
)
from tables.serializers.model_serializers.llm_serializers import SystemOneConfigSerializer
from tables.serializers.model_serializers.node_serializers.basic_node_serializers import (
    _reads_surfaces,
)
from tables.serializers.model_serializers.python_serializers import (
    _CODE_EDIT_LOCK_CONTEXT_KEY,
)
from tables.serializers.model_serializers.realtime_serializers import (
    TwilioAuthTokenSecretSerializer,
)
from tables.serializers.serializers import (
    GraphNodesPartialExportSerializer,
    ImportRequestSerializer,
)
from tables.serializers.transfer_job_serializers import (
    ClassificationDecisionTableExportJobCreateSerializer,
    ExportJobCreatedSerializer,
    ExportJobCreateSerializer,
    KnowledgeExportJobCreateSerializer,
)
from tables.serializers.utils.mixins import assert_node_ref_in_graph
from tables.services.cdt_explain.service import CdtExplainService
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.classification_decision_table_node_service import (
    ClassificationDecisionTableNodeService,
)
from tables.services.copy_services import (
    AuditFilterPresetCopyService,
    GraphCopyService,
    McpToolCopyService,
    PythonCodeToolCopyService,
)
from tables.services.delete_services import (
    ElevenLabsRealtimeConfigDeleteService,
    GeminiRealtimeConfigDeleteService,
    GraphDeleteService,
    GraphVersionDeleteService,
    OpenAIRealtimeConfigDeleteService,
    SystemOneConfigDeleteService,
)
from tables.services.graph_bulk_save_service import GraphBulkSaveService
from tables.services.graph_bulk_save_service.registry import TRIGGER_NODE_LIST_KEYS
from tables.services.import_export_service import (
    ViewSetImportExportService,
    read_sync_import_envelope,
)
from tables.services.key_value_table_service import KeyValueTableService
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.rows import _show_only_viewable_files
from tables.services.machine_file_access.tool_lock import PythonToolCodeLock
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunKind, RunSubject, assert_run_admitted
from tables.services.secrets import secret_resolver, secret_service, secret_usage_service
from tables.services.secrets.request_actor import actor_from_request
from tables.services.secrets.secret_use_checks import (
    check_agent_node_write,
    check_elevenlabs_realtime_config_write,
    check_gemini_realtime_config_write,
    check_mcp_tool_write,
    check_openai_realtime_config_write,
    check_python_code_tool_config_write,
    check_python_code_tool_write,
    check_python_node_write,
    check_realtime_config_write,
    check_realtime_transcription_config_write,
    check_system_one_config_write,
    check_task_node_write,
    check_telegram_trigger_node_write,
    check_twilio_channel_write,
    check_webhook_trigger_node_write,
    check_webhook_trigger_write,
)
from tables.services.storage_service.usage import _flow_storage_access_summary
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.tools_usage_service import (
    get_mcp_tool_usage_detail,
    get_python_code_tool_usage_detail,
)
from tables.services.transfer_jobs.export_definitions import export_definition
from tables.services.trigger_nodes import TriggerNodeInspector, trigger_node_access
from tables.services.twilio_service import TwilioService, TwilioServiceError
from tables.services.webhook_trigger_service import WebhookTriggerService
from tables.swagger_schemas.audit_filter_preset_schemas import (
    AUDIT_FILTER_PRESET_COPY,
    AUDIT_FILTER_PRESET_DOMAIN,
    AUDIT_FILTER_PRESET_EXPORT_JOBS,
    AUDIT_FILTER_PRESET_IMPORT,
)
from tables.swagger_schemas.bulk_delete_schemas import (
    ELEVENLABS_REALTIME_CONFIG_BULK_DELETE_POST,
    GEMINI_REALTIME_CONFIG_BULK_DELETE_POST,
    GRAPH_BULK_DELETE_POST,
    GRAPH_VERSION_BULK_DELETE_POST,
    OPENAI_REALTIME_CONFIG_BULK_DELETE_POST,
    SYSTEM_ONE_CONFIG_BULK_DELETE_POST,
)
from tables.swagger_schemas.common_schemas import (
    FLOW_WITH_TRIGGER_NODES_403_RESPONSE,
    FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE,
)
from tables.swagger_schemas.graph_copy_schemas import GRAPH_COPY_POST
from tables.swagger_schemas.graph_delete_by_uuid_schemas import (
    GRAPH_DELETE_BY_UUID_DELETE,
)
from tables.swagger_schemas.key_value_schemas import KEY_VALUE_TABLE_USAGE_GET
from tables.swagger_schemas.knowledge_schemas.graph_bulk_save_schemas import (
    SAVE_FLOW_SWAGGER as _SAVE_FLOW_SWAGGER,
)
from tables.swagger_schemas.partial_import_schemas import PARTIAL_IMPORT_SWAGGER
from tables.swagger_schemas.secret_schemas import SECRET_USAGE_GET, SECRET_VALUE_PUT
from tables.swagger_schemas.tools_schemas import (
    MCP_TOOL_BULK_DELETE_POST,
    MCP_TOOL_COPY_POST,
    MCP_TOOL_FAVORITE_DELETE,
    MCP_TOOL_FAVORITE_POST,
    MCP_TOOL_IMPORT_POST,
    PYTHON_CODE_TOOL_BULK_DELETE_POST,
    PYTHON_CODE_TOOL_COPY_POST,
    PYTHON_CODE_TOOL_FAVORITE_DELETE,
    PYTHON_CODE_TOOL_FAVORITE_POST,
    PYTHON_CODE_TOOL_IMPORT_POST,
    TOOL_ORDERING_PARAMETER,
)
from tables.swagger_schemas.tools_usage_schemas import (
    MCP_TOOL_USAGE_DETAIL_GET,
    MCP_TOOL_USAGE_POST,
    PYTHON_CODE_TOOL_USAGE_DETAIL_GET,
    PYTHON_CODE_TOOL_USAGE_POST,
)
from tables.swagger_schemas.twilio_schemas import (
    REALTIME_CHANNEL_LOOKUP_BY_TOKEN_GET,
    TWILIO_CHANNEL_PHONE_NUMBERS_GET,
    TWILIO_CONFIGURE_WEBHOOK_POST,
)
from tables.swagger_schemas.webhook_schemas import (
    SCHEDULE_TRIGGER_NODE_WRITE,
    TELEGRAM_TRIGGER_NODE_REGISTER_WEBHOOK_POST,
    TELEGRAM_TRIGGER_NODE_WEBHOOK_INFO_GET,
    TELEGRAM_TRIGGER_NODE_WRITE,
    WEBHOOK_TRIGGER_CREATE,
    WEBHOOK_TRIGGER_FLOWS_GET,
    WEBHOOK_TRIGGER_NODE_CREATE,
    WEBHOOK_TRIGGER_NODE_PARTIAL_UPDATE,
    WEBHOOK_TRIGGER_NODE_UPDATE,
    WEBHOOK_TRIGGER_PARTIAL_UPDATE,
    WEBHOOK_TRIGGER_STOP_LEGACY_URL_POST,
    WEBHOOK_TRIGGER_UPDATE,
)
from tables.utils.helpers import natural_sort_key
from tables.validators.knowledge_node_validator import KnowledgeNodeValidator
from tables.views.mixins import (
    EXPORT_JOB_THROTTLE_CLASSES,
    BulkDeleteActionMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    FlowNodeSaveLockViewSetMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    TriggerNodeUsePermissionMixin,
    _ItemBulkDeleteToRecycleBinMixin,
)
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from tables.views.role_access_mixin import RoleAccessActionMixin
from tables.views.secret_use import (
    SecretUseCheckedViewSetMixin,
)
from user_audit.context import mark_request_handled
from user_audit.read_only import not_a_user_change, reads_only
from user_audit.recorder import record_copy, record_user_action
from user_audit.targets import fields_to_describe
from utils.logger import logger
from utils.pagination import DefaultLimitOffsetPagination

redis_service = RedisService()


# The rows of a node's file access list, as its serializer and its content hash read them.
_STORAGE_ACCESS_ROWS = "storage_access_list__storage_items__storage_file"


@extend_schema_view(bulk_delete=extend_schema(**SYSTEM_ONE_CONFIG_BULK_DELETE_POST))
class SystemOneConfigReadWriteViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, BulkDeleteActionMixin, ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = SystemOneConfigDeleteService
    secret_use_check = check_system_one_config_write
    queryset = SystemOneConfig.objects.select_related(
        "api_key_secret", "llm_config"
    ).prefetch_related(*authorship_prefetches())
    serializer_class = SystemOneConfigSerializer


class ContentHashPreconditionMixin:
    # """Passes content_hash from request data to the model instance before saving.

    # The model's ContentHashMixin.save() validates _expected_hash against the DB,
    # raising 409 Conflict on mismatch. Omitting content_hash skips the check.
    # Scripts can also set instance._expected_hash = hash before calling .save().
    # """

    def perform_update(self, serializer):
        incoming_hash = self.request.data.get("content_hash")
        if incoming_hash is not None:
            serializer.instance._expected_hash = incoming_hash
        super().perform_update(serializer)


class _FlowContentViewSetMixin(EntityPermissionQuerysetMixin):
    """A row the view serves belongs to a flow and follows it.

    Reading it needs View on its flow, any write Edit on it (the view's action map says
    which action is a write); a row of a flow the caller cannot view is not found. Place
    it before the org scoping mixin, like `EntityPermissionQuerysetMixin`.
    """

    entity_permission_kind = "flow"
    entity_permission_root_path = "graph"

    def _narrow_parent_field(self, serializer) -> None:
        super()._narrow_parent_field(serializer)
        row = serializer.instance
        # A list renders many rows and writes none.
        parent = serializer.fields.get("graph") if isinstance(row, Model) else None
        if parent is None or parent.read_only:
            return
        # A row stays in its flow, so what it references is never carried into a flow it
        # was not checked on. Its own flow is accepted (a PUT echoes it back); any other
        # value, whether missing, hidden, foreign or viewable, gets the same answer.
        parent.queryset = parent.queryset.filter(pk=row.graph_id)
        parent.allow_null = False
        for refusal in ("does_not_exist", "null"):
            parent.error_messages[refusal] = "graph cannot be changed"


@extend_schema_view(
    copy=extend_schema(**PYTHON_CODE_TOOL_COPY_POST),
    list=extend_schema(parameters=[TOOL_ORDERING_PARAMETER]),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class PythonCodeToolViewSet(
    SecretUseCheckedViewSetMixin,
    EntityPermissionQuerysetMixin,
    OrgScopedHybridViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    _ItemBulkDeleteToRecycleBinMixin,
    RecycleBinActionsMixin,
    RoleAccessActionMixin,
    viewsets.ModelViewSet,
):
    """
    A viewset for viewing and editing PythonCodeTool instances.
    Built-in tools are global; custom tools are org-owned.
    Prevents modifications or deletions of built-in tools.

    Each tool is checked per item. A built-in tool takes no rule of any role: it is
    seen through the role's Default Actions for tools, and the protection above
    keeps it unchanged whatever those hold.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    entity_permission_kind = "python_tool"
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "copy": Permission.CREATE,
        "bulk_delete": Permission.DELETE,
        "usage": Permission.READ,
        "usage_detail": Permission.READ,
        "favorite": Permission.READ,
        "export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
        "role_access": Permission.READ,
    }
    recycle_bin_resource_key = RecycleBinSource.PYTHON_TOOL
    global_visibility_q = Q(built_in=True)
    custom_create_values = {"built_in": False}
    export_job_definition = export_definition(TransferJob.MainEntity.PYTHON_CODE_TOOL)

    copy_service_class = PythonCodeToolCopyService
    copy_serializer_class = PythonCodeToolSerializer

    queryset = (
        PythonCodeTool.objects.all()
        .select_related("python_code")
        .prefetch_related(
            "labels", linked_secrets_prefetch("python_code"), *authorship_prefetches()
        )
    )
    serializer_class = PythonCodeToolSerializer
    secret_use_check = check_python_code_tool_write
    filter_backends = [DjangoFilterBackend]
    filterset_class = PythonCodeToolFilter

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.PYTHON_CODE_TOOL)

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the tool, unless the caller may not change what it runs or new variables
        break connections the caller didn't confirm.

        Raises:
            MachineFileAccessDeniedError: The save changes what the tool runs with files
                and the caller lacks a file action of a machine it is allowed in.
            ToolUpdateBreaksConnectionsError: The new variables make a setting required
                that some allowed connections don't set, and the request lacks
                `?confirm_broken_connections=true`.
        """
        # The checks below and the secret Use check must judge the tool as this save
        # finds it: an instance read before another save of it committed would let this
        # save pass on, or write back, what that save changed (its `use_storage` for one).
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=PythonCodeTool.all_objects.select_for_update(of=("self",))
        )
        self._code_lock().assert_may_change_tool_code(
            serializer.instance, serializer.validated_data
        )
        confirmed = self.request.query_params.get("confirm_broken_connections", "").lower()
        if "variables" in serializer.validated_data and confirmed != "true":
            broken, hidden_count = ToolConnectionImpactService.find_broken_connections(
                serializer.instance,
                serializer.validated_data["variables"],
                _resolver=self.get_entity_permission_resolver(),
            )
            if broken or hidden_count:
                raise ToolUpdateBreaksConnectionsError(broken, hidden_count)
        super().perform_update(serializer)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        # Only a response about one tool tells why its code is locked: a list would read
        # the reach of every tool on the page.
        if self.action in ("retrieve", "update", "partial_update"):
            context[_CODE_EDIT_LOCK_CONTEXT_KEY] = self._code_lock()
        return context

    def _code_lock(self) -> PythonToolCodeLock:
        return PythonToolCodeLock(MachineFileAccessCeiling(self.get_entity_permission_resolver()))

    def get_queryset(self):
        # Only a user has favorites; any other caller (a plugin service account,
        # the system API key) sees none rather than a filter on a non-user.
        author = resolve_author(self.request.user)
        is_favorite = (
            Exists(PythonCodeToolFavorite.objects.filter(user=author, tool=OuterRef("pk")))
            if author is not None
            else Value(False)
        )
        queryset = super().get_queryset().annotate(is_favorite=is_favorite)
        ordering = ["-id"]
        if self.request.query_params.get("ordering") == "favorite":
            ordering = ["-is_favorite", "-id"]
        return queryset.order_by(*ordering)

    def get_permissions(self):
        permissions = super().get_permissions()
        # A favorite belongs to a person.
        if self.action == "favorite":
            return [*permissions, DenyPluginCredential()]
        return permissions

    def check_copy_allowed(self, request, instance) -> None:
        # A copy of a built-in tool with libraries gets a venv with them in this org.
        if instance.built_in and instance.libraries:
            effective_permissions = PermissionResolver().resolve(
                user=request.user, org_id=self.get_active_org_id()
            )
            if not effective_permissions.can(ResourceType.VENVS, Permission.CREATE):
                raise BuiltInToolCopyRequiresVenvCreateError()

    @extend_schema(methods=["POST"], **PYTHON_CODE_TOOL_FAVORITE_POST)
    @extend_schema(methods=["DELETE"], **PYTHON_CODE_TOOL_FAVORITE_DELETE)
    @action(detail=True, methods=["post", "delete"], url_path="favorite")
    def favorite(self, request, pk=None):
        tool = self.get_object()
        if request.method == "POST":
            PythonCodeToolFavorite.objects.get_or_create(user=request.user, tool=tool)
        else:
            PythonCodeToolFavorite.objects.filter(user=request.user, tool=tool).delete()
        return Response(status=status.HTTP_200_OK)

    @extend_schema(**PYTHON_CODE_TOOL_BULK_DELETE_POST)
    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        # Built-in tools are silently excluded, never rejected: they belong to no organization.
        return self._bulk_delete_to_recycle_bin(request)

    @extend_schema(**PYTHON_CODE_TOOL_USAGE_POST)
    @action(detail=False, methods=["post"], url_path="usage")
    @reads_only
    def usage(self, request):
        return self._usage_response(request, PythonCodeTool)

    @extend_schema(**PYTHON_CODE_TOOL_USAGE_DETAIL_GET)
    @action(detail=True, methods=["get"], url_path="usage-detail")
    def usage_detail(self, request, pk=None):
        return self._usage_detail_response(pk, get_python_code_tool_usage_detail, "PythonCodeTool")

    @extend_schema(**PYTHON_CODE_TOOL_IMPORT_POST)
    @action(detail=False, methods=["post"], url_path="import")
    def import_entity(self, request):
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        vd = file_serializer.validated_data
        data = self.import_export_service.import_entity(
            vd["file"],
            user=request.user,
            settings=ImportSettings(import_labels=vd["import_labels"]),
            org_id=self.get_active_org_id(),
        )
        return Response(data, status=status.HTTP_200_OK)


class _PythonCodeToolConfigFilter(filters.FilterSet):
    tool = _item_id_filter("tool_id")

    class Meta:
        model = PythonCodeToolConfig
        fields = ["tool", "name"]


class PythonCodeToolConfigViewSet(
    SecretUseCheckedViewSetMixin,
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    viewsets.ModelViewSet,
):
    """A configuration of a python tool follows its tool: reading needs View on it, any write Edit.

    A configuration belongs to an organization while its tool may be a shared built-in
    one, so the rows are scoped by their own organization and only the permissions
    follow the tool. A configuration created under a tool, or moved to one, needs Edit
    on that tool.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "python_tool"
    entity_permission_root_path = "tool"
    queryset = PythonCodeToolConfig.objects.select_related("tool").prefetch_related(
        *authorship_prefetches(last_edit=False)
    )
    serializer_class = PythonCodeToolConfigSerializer
    secret_use_check = check_python_code_tool_config_write
    filter_backends = [DjangoFilterBackend]
    filterset_class = _PythonCodeToolConfigFilter


class PythonCodeResultReadViewSet(
    OrgScopedViewSetMixin, mixins.RetrieveModelMixin, viewsets.GenericViewSet
):
    """The result of one run of code, read back by its execution id.

    Only whoever started the run reads its result: the run may be of a tool or a flow
    another caller cannot view, and the id must not stand in for that check. A run no
    person started (no author) is read by nobody here.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    queryset = PythonCodeResult.objects.all()
    serializer_class = PythonCodeResultSerializer

    def get_queryset(self):
        author = resolve_author(self.request.user)
        if author is None:
            return PythonCodeResult.objects.none()
        return super().get_queryset().filter(created_by=author)


@extend_schema_view(
    bulk_delete=extend_schema(**GRAPH_BULK_DELETE_POST),
    copy=extend_schema(**GRAPH_COPY_POST),
    export_jobs=extend_schema(request=KnowledgeExportJobCreateSerializer),
)
class GraphViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    RecycleBinActionsMixin,
    RoleAccessActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    entity_permission_kind = "flow"
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "copy": Permission.CREATE,
        "export_jobs": Permission.EXPORT,
        "partial_export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
        "partial_import": Permission.UPDATE,
        "save_flow": Permission.UPDATE,
        "delete_by_uuid": Permission.DELETE,
        "bulk_delete": Permission.DELETE,
        "subflow_usage": Permission.READ,
        "role_access": Permission.READ,
        "storage_access_summary": Permission.READ,
    }
    recycle_bin_resource_key = RecycleBinSource.FLOW
    copy_service_class = GraphCopyService
    copy_serializer_class = GraphLightSerializer
    delete_service_class = GraphDeleteService
    export_job_definition = export_definition(TransferJob.MainEntity.FLOW)
    export_job_request_serializer_class = KnowledgeExportJobCreateSerializer

    # The rows before the organization and the caller's permissions narrow them.
    queryset = Graph.objects.order_by("-id")
    serializer_class = GraphSerializer
    filter_backends = [DjangoFilterBackend, LabelFilterBackend]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.GRAPH)

    def get_queryset(self):
        if self.action == "storage_access_summary":
            # The summary reads the nodes itself; the detail prefetches would go unused.
            return super().get_queryset()
        return (
            super()
            .get_queryset()
            .prefetch_related(
                Prefetch(
                    "python_node_list",
                    queryset=PythonNode.objects.select_related("python_code").prefetch_related(
                        linked_secrets_prefetch("python_code"), _STORAGE_ACCESS_ROWS
                    ),
                ),
                Prefetch(
                    "file_extractor_node_list",
                    queryset=FileExtractorNode.objects.prefetch_related(_STORAGE_ACCESS_ROWS),
                ),
                Prefetch("key_value_node_list", queryset=KeyValueNode.objects.all()),
                Prefetch(
                    "audio_transcription_node_list",
                    queryset=AudioTranscriptionNode.objects.prefetch_related(_STORAGE_ACCESS_ROWS),
                ),
                Prefetch("edge_list", queryset=Edge.objects.all()),
                Prefetch(
                    "webhook_trigger_node_list",
                    queryset=WebhookTriggerNode.objects.select_related(
                        "python_code"
                    ).prefetch_related(
                        linked_secrets_prefetch("python_code"), _STORAGE_ACCESS_ROWS
                    ),
                ),
                Prefetch("decision_table_node_list", queryset=DecisionTableNode.objects.all()),
                Prefetch(
                    "classification_decision_table_node_list",
                    queryset=ClassificationDecisionTableNode.objects.select_related(
                        "pre_python_code", "post_python_code"
                    ).prefetch_related(
                        linked_secrets_prefetch("pre_python_code"),
                        linked_secrets_prefetch("post_python_code"),
                        f"pre_{_STORAGE_ACCESS_ROWS}",
                        f"post_{_STORAGE_ACCESS_ROWS}",
                    ),
                ),
                Prefetch(
                    "subgraph_node_list",
                    queryset=SubGraphNode.objects.select_related("subgraph").prefetch_related(
                        "subgraph__tags"
                    ),
                ),
                Prefetch(
                    "task_node_list",
                    queryset=TaskNode.objects.select_related("inline_surface").prefetch_related(
                        "surface_list",
                        "inline_surface__python_tools",
                        "inline_surface__mcp_tools",
                        "inline_surface__storage_items",
                        "inline_surface__knowledge__naive_search_config",
                        "inline_surface__knowledge__graph_basic_search_config",
                        "inline_surface__knowledge__graph_local_search_config",
                        "inline_surface__knowledge__graph_global_search_config",
                        "inline_surface__knowledge__graph_drift_search_config",
                    ),
                ),
                Prefetch(
                    "agent_node_list",
                    queryset=AgentNode.objects.select_related("inline_surface").prefetch_related(
                        "surface_list",
                        "tasks",
                        "tasks__context_tasks",
                        "inline_surface__python_tools",
                        "inline_surface__mcp_tools",
                        "inline_surface__storage_items",
                        "inline_surface__knowledge__naive_search_config",
                        "inline_surface__knowledge__graph_basic_search_config",
                        "inline_surface__knowledge__graph_local_search_config",
                        "inline_surface__knowledge__graph_global_search_config",
                        "inline_surface__knowledge__graph_drift_search_config",
                    ),
                ),
                Prefetch("end_node", queryset=EndNode.objects.all()),
                Prefetch(
                    "telegram_trigger_node_list",
                    queryset=TelegramTriggerNode.objects.all(),
                ),
                Prefetch(
                    "schedule_trigger_node_list",
                    queryset=ScheduleTriggerNode.objects.all(),
                ),
                "start_node_list",
                Prefetch("graph_note_list", queryset=GraphNote.objects.all()),
                Prefetch(
                    "knowledge_node_list",
                    queryset=KnowledgeNode.objects.select_related(
                        "source_collection",
                        "naive_search_config",
                        "graph_basic_search_config",
                        "graph_local_search_config",
                        "graph_global_search_config",
                        "graph_drift_search_config",
                    ),
                ),
                "labels",
                *GraphSerializer.authorship_prefetch_lookups(),
            )
        )

    def perform_create(self, serializer):
        org_id = self.get_active_org_id()
        # One transaction: the flow never exists without what is written with it, the
        # rules that hide it from roles among them (NewEntityPermissionWriter).
        with transaction.atomic():
            created_graph = serializer.save(
                org_id=org_id, created_by=resolve_author(self.request.user)
            )
            GraphOrganization.objects.create(graph=created_graph)

    def check_copy_allowed(self, request, instance) -> None:
        # Copied trigger nodes are live at once (they share the source's webhook trigger).
        if TriggerNodeInspector.has_any_in_graph(instance):
            trigger_node_access.assert_user_may_recreate(request.user, instance.org_id)
        # What the copy references, its code's secrets among them, is checked by
        # `GraphCopyService.copy` before it writes anything.

    @extend_schema(
        request=GraphNodesPartialExportSerializer,
        responses={202: ExportJobCreatedSerializer},
        description=(
            "Queue an export of nodes of this flow (and of the edges between them) with "
            "their dependencies. The job's archive holds `export.json`, which "
            "`partial-import` takes. A node or edge id outside this flow's organization "
            "fails the job as `not_found`."
        ),
    )
    @action(
        detail=True,
        methods=["post"],
        url_path="partial-export-jobs",
        throttle_classes=EXPORT_JOB_THROTTLE_CLASSES,
    )
    @reads_only
    def partial_export_jobs(self, request, pk=None):
        author = self.export_job_author()
        serializer = GraphNodesPartialExportSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        graph = self.get_object()
        return self.start_export_job(
            author,
            export_definition(TransferJob.MainEntity.FLOW_NODES),
            {**serializer.validated_data, "ids": [graph.pk]},
        )

    @extend_schema(
        request={"multipart/form-data": ImportRequestSerializer},
        responses={
            200: OpenApiResponse(description="Import summary with created/skipped entity counts"),
            403: FLOW_WITH_TRIGGER_NODES_403_RESPONSE,
        },
    )
    @action(detail=False, methods=["post"], url_path="import")
    def import_entity(self, request):
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)

        vd = file_serializer.validated_data
        org_id = self.get_active_org_id()
        if vd["replace_existing"]:
            # Replacing overwrites existing flows in place, like partial_import and
            # save_flow; the action map only gates CREATE. Edit on some flow, refused
            # early: Edit on the very flow it replaces is asked when the import writes
            # over it (`GraphStrategy._assert_may_replace`).
            assert_org_permission(request.user, org_id, ResourceType.FLOWS, Permission.UPDATE)

        data = self.import_export_service.import_entity(
            vd["file"],
            user=request.user,
            settings=ImportSettings(
                preserve_uuids=vd["preserve_uuids"],
                replace_existing=vd["replace_existing"],
                import_labels=vd["import_labels"],
            ),
            org_id=org_id,
        )
        return Response(data, status=status.HTTP_200_OK)

    @extend_schema(**PARTIAL_IMPORT_SWAGGER)
    @action(detail=True, methods=["post"], url_path="partial-import")
    def partial_import(self, request, pk=None):
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)

        graph = self.get_object()
        data = read_sync_import_envelope(file_serializer.validated_data["file"])
        if not isinstance(data, dict):
            raise DRFValidationError("Invalid import file: expected a JSON object")
        org_id = self.get_active_org_id()
        effective_permissions = PermissionResolver().resolve(user=request.user, org_id=org_id)
        partial_import_service = PartialImportService(entity_registry)
        result = partial_import_service.import_data(
            export_data=data,
            graph=graph,
            org_id=org_id,
            user=request.user,
            effective_permissions=effective_permissions,
            serializer_context=self.get_serializer_context(),
        )
        return Response(
            {
                "content": result.content,
                "summary": result.id_mapper.get_detailed_summary(entity_registry),
            },
            status=status.HTTP_200_OK,
        )

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        # The write drops the prefetched node lists; rendering from a fresh prefetched
        # graph keeps the response from querying once per node.
        refreshed = self.get_queryset().get(pk=instance.pk)

        GraphEditNotifier.notify_graph_saved(
            graph_id=refreshed.pk,
            new_save_version=refreshed.save_version,
            user=request.user,
            saved_at=timezone.now().isoformat(),
        )
        return Response(self.get_serializer(refreshed).data)

    @extend_schema(**_SAVE_FLOW_SWAGGER)
    @action(detail=True, methods=["post"], url_path="save")
    def save_flow(self, request, pk=None):
        input_serializer = GraphBulkSaveInputSerializer(data=request.data)
        if not input_serializer.is_valid():
            return Response({"errors": input_serializer.errors}, status=status.HTTP_400_BAD_REQUEST)

        graph = self.get_object()
        # Creating or editing a trigger node, even only moving it, needs Run on this
        # flow; deleting one does not. Checked after get_object so a foreign or hidden
        # flow stays a 404.
        if any(input_serializer.validated_data[key] for key in TRIGGER_NODE_LIST_KEYS):
            trigger_node_access.assert_may_write(request.user, graph)
        try:
            GraphBulkSaveService().save(graph, input_serializer.validated_data, request=request)
        except BulkSaveValidationError as exc:
            return Response({"errors": exc.errors}, status=status.HTTP_400_BAD_REQUEST)
        # GraphSaveVersionConflictError propagates → DRF returns 409 automatically.

        refreshed = self.get_queryset().get(pk=pk)

        GraphEditNotifier.notify_graph_saved(
            graph_id=refreshed.pk,
            new_save_version=refreshed.save_version,
            user=request.user,
            saved_at=timezone.now().isoformat(),
        )

        return Response(
            GraphSerializer(refreshed, context=self.get_serializer_context()).data,
            status=status.HTTP_200_OK,
        )

    @action(detail=True, methods=["get"], url_path="subflow-usage")
    def subflow_usage(self, request, pk=None):
        """Return the flows that use this flow as a subflow.

        `parent_flows` names every one (references show names); a flow the caller cannot
        view has a null id. `parent_flow_ids` lists the ids of the flows the caller may
        view only. One query.
        """
        graph = self.get_object()
        using_flow_ids = SubGraphNode.objects.filter(
            subgraph=graph, graph__org_id=self.get_active_org_id()
        ).values("graph_id")
        parents = (
            self.get_entity_permission_resolver()
            .with_actions(kind_for("flow"), Graph.objects.filter(pk__in=using_flow_ids))
            .order_by("pk")
            .values_list("pk", "name", _MASK_ANNOTATION)
        )
        shown = [
            _shown_reference(flow_id, name, viewable=bool(mask & Permission.READ))
            for flow_id, name, mask in parents
        ]
        return Response(
            {
                "parent_flow_ids": [parent["id"] for parent in shown if parent["id"] is not None],
                "parent_flows": shown,
            }
        )

    @extend_schema(
        summary="Files the flow's nodes may act on",
        description=(
            "Every file and folder a live node of the flow may act on, by path, with each "
            "node and its actions: `[{storage_file, path, item_type, nodes: [{node_type, "
            "node_id, node_name, actions}]}]`. `actions` are the flags a node's file access "
            "list or surfaces allow (`list`, `view`, `edit`, `delete`), denies applied. "
            "Paths are always shown; `storage_file` is null for one the caller cannot view. "
            "Needs View on the flow."
        ),
        responses={200: OpenApiResponse(description="The flow's files, ordered by path.")},
    )
    @action(detail=True, methods=["get"], url_path="storage-access-summary")
    def storage_access_summary(self, request, pk=None):
        resolver = self.get_entity_permission_resolver()
        summary = _flow_storage_access_summary(
            self.get_object(),
            shown_surfaces=(
                Surface.objects.filter(NodeSurfaceService._shown_surfaces(resolver))
                if _reads_surfaces(request)
                else None
            ),
        )
        _show_only_viewable_files(summary, resolver)
        return Response(summary)

    @extend_schema(**GRAPH_DELETE_BY_UUID_DELETE)
    @action(
        detail=False,
        methods=["delete"],
        url_path=r"uuid/(?P<graph_uuid>[0-9a-fA-F-]{36})",
    )
    def delete_by_uuid(self, request, graph_uuid: str):
        try:
            parsed_uuid = uuid.UUID(graph_uuid)
        except ValueError:
            return Response(
                {"message": "Invalid graph UUID format"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        graph = self.get_queryset().filter(uuid=parsed_uuid).first()
        if graph is None:
            return Response(
                {"message": "Provided graph does not exist"},
                status=status.HTTP_404_NOT_FOUND,
            )

        self.check_object_permissions(request, graph)
        self.perform_destroy(graph)
        return Response(status=status.HTTP_204_NO_CONTENT)


class GraphLightViewSet(
    EntityPermissionQuerysetMixin, OrgScopedViewSetMixin, viewsets.ReadOnlyModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    entity_permission_kind = "flow"
    queryset = (
        Graph.objects.defer("metadata")
        .prefetch_related("tags", "labels", *authorship_prefetches())
        .order_by("-id")
    )
    serializer_class = GraphLightSerializer
    filter_backends = [
        DjangoFilterBackend,
        drf_filters.SearchFilter,
        LabelFilterBackend,
    ]
    filterset_fields = ["epicchat_enabled"]
    search_fields = ["name", "description"]


class _GraphVersionFilter(FilterSet):
    graph_id = _item_id_filter("graph_id")


@extend_schema_view(
    list=extend_schema(
        description=(
            "Returns a paginated list of graph versions for the given graph. "
            "Soft-deleted versions are excluded. "
            "Use the `graph_id` query parameter to filter by a specific graph."
        ),
        parameters=[
            OpenApiParameter(
                name="graph_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter versions by graph ID.",
            )
        ],
    ),
    restore=extend_schema(
        summary="Restore the graph to the state captured in this version, with optional auto-backup before restoring.",
        description=(
            "Restores the target graph to the exact state stored in this version's snapshot. "
            "Before applying the snapshot, the service validates that all external dependencies "
            "(LLMs, tools, knowledge sources) referenced in the snapshot are still available; "
            "any that are missing are stripped and reported in the `warnings` list. "
            "If the `backup` query parameter is `true`, the current graph state is saved as a new "
            "version before restoring, and its ID is returned in `auto_backup_version_id`. "
            "Uses optimistic locking via `save_version` to prevent overwriting concurrent edits. "
            "A snapshot holding a trigger node (webhook, Telegram, schedule) also requires USE "
            "on flows; without it the response is 403 "
            "`flow_with_trigger_nodes_requires_use_permission` and nothing is written. "
            "A snapshot whose code declares a secret, whether or not it still exists, also "
            "requires USE on secrets; without it the response is 403 "
            "`code_with_secrets_requires_secrets_use_permission` and nothing is written."
        ),
        request=RestoreVersionInputSerializer,
        responses={
            200: inline_serializer(
                name="RestoreResponse",
                fields={
                    "graph_id": serializers.IntegerField(),
                    "warnings": serializers.ListField(child=serializers.DictField()),
                    "auto_backup_version_id": serializers.IntegerField(allow_null=True),
                },
            ),
            403: FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE,
        },
        parameters=[
            OpenApiParameter(
                name="backup",
                type=OpenApiTypes.BOOL,
                location=OpenApiParameter.QUERY,
                required=False,
                description="If true, creates a backup version before restoring.",
            )
        ],
    ),
    create_graph=extend_schema(
        summary="Create a new independent graph from this version's snapshot.",
        description=(
            "Creates a new, fully independent graph from the snapshot stored in this version. "
            "The new graph is a copy — it does not remain linked to the original. "
            "Missing dependencies are stripped from the snapshot and reported in `warnings`. "
            "Returns the ID of the newly created graph. A snapshot holding a trigger node "
            "(webhook, Telegram, schedule) also requires USE on flows; without it the response "
            "is 403 `flow_with_trigger_nodes_requires_use_permission` and nothing is written. "
            "A snapshot whose code declares a secret, whether or not it still exists, also "
            "requires USE on secrets; without it the response is 403 "
            "`code_with_secrets_requires_secrets_use_permission` and nothing is written."
        ),
        request=None,
        responses={
            201: inline_serializer(
                name="CreateFromVersionResponse",
                fields={
                    "graph_id": serializers.IntegerField(),
                    "warnings": serializers.ListField(child=serializers.DictField()),
                },
            ),
            403: FLOW_WITH_TRIGGER_NODES_OR_SECRET_CODE_403_RESPONSE,
        },
    ),
    preview=extend_schema(
        summary="Preview the snapshot that restoring this version would apply.",
        description=(
            "Read-only: runs the same conversion and dependency filtering as restore and "
            "create-graph, then returns the result without persisting anything. Missing "
            "dependencies are nulled or dropped and reported in `warnings`, keyed by the "
            "version's original node ids. Credential-named fields in the snapshot's "
            "graph-level `metadata` are returned as null. A Key-Value node's "
            "`key_value_table` is the id of the flow organization's table a restore by the "
            "caller would bind (same id and name, else same name), or null when none matches "
            "or the caller lacks the node mode's Key-Value table permissions; "
            "`key_value_table_name` is the name stored in the version. `node_authorship` "
            "maps each snapshot node id to the node's author and last editor with their "
            "times, as recorded when the version was saved; a user removed from the "
            "organization or deleted is null, and the map is empty for a version saved "
            "before node authorship was recorded."
        ),
        responses={
            200: GraphVersionPreviewResponseSerializer,
            403: OpenApiResponse(description="The caller has no FLOWS READ permission."),
            404: OpenApiResponse(description="No such version in the caller's organization."),
        },
    ),
    all=extend_schema(
        summary="List all graph versions including soft-deleted ones.",
        description=(
            "Returns all graph versions including those that have been soft-deleted. "
            "Intended for audit or recovery workflows where deleted versions need to be visible. "
            "Use the `graph_id` query parameter to scope results to a specific graph."
        ),
        responses={200: GraphVersionReadSerializer(many=True)},
        parameters=[
            OpenApiParameter(
                name="graph_id",
                type=OpenApiTypes.INT,
                location=OpenApiParameter.QUERY,
                required=False,
                description="Filter versions by graph ID.",
            )
        ],
    ),
    bulk_delete=extend_schema(**GRAPH_VERSION_BULK_DELETE_POST),
)
class GraphVersionViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    # Names the served model for user-action and plugin-activity records (`model_of`); never
    # queried, every action reads through its own lookup.
    queryset = GraphVersion.objects.none()
    # How a version reaches its org, for the user-action records that name it (`org_row`).
    org_filter_path = "graph__org_id"
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    # A version is its flow's content: saving or removing one edits the flow. Creating a
    # flow from a version copies its flow: View on it and Create on flows.
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        "create": Permission.UPDATE,
        "destroy": Permission.UPDATE,
        "all": Permission.READ,
        "restore": Permission.UPDATE,
        "create_graph": Permission.CREATE,
        "bulk_delete": Permission.UPDATE,
        "preview": Permission.READ,
    }
    delete_service_class = GraphVersionDeleteService
    filter_backends = [DjangoFilterBackend]
    filterset_class = _GraphVersionFilter

    def get_queryset(self):
        manager = GraphVersion.all_objects if self.action == "all" else GraphVersion.objects
        qs = manager.all()
        if self.action in ("list", "all"):
            qs = qs.defer("snapshot", "dependencies")
        # Built here rather than by the mixins, which narrow `queryset`: the manager
        # depends on the action. A version of a flow the caller cannot view is not found.
        return qs.filter(
            graph__org_id=self.get_active_org_id(),
            graph__in=self._viewable_items().values("pk"),
        ).order_by("-created_at", "-id")

    def get_serializer_class(self):
        if self.action == "create":
            return GraphVersionCreateSerializer
        if self.action in ("update", "partial_update"):
            return GraphVersionUpdateSerializer
        return GraphVersionReadSerializer

    def create(self, request, *args, **kwargs):
        # The flow field requires Edit on the flow, and answers a flow of another org or
        # one the caller cannot view like a missing one.
        write_serializer = self.get_serializer(data=request.data)
        write_serializer.is_valid(raise_exception=True)

        graph = write_serializer.validated_data["graph"]

        version = GraphVersioningService().save_version(
            graph=graph,
            name=write_serializer.validated_data["name"],
            description=write_serializer.validated_data.get("description", ""),
        )
        # Recorded here, not in the service: a restore's backup version and an imported
        # flow's version are part of the restore or import that request records.
        record_user_action(action=UserAction.CREATED, org_id=graph.org_id, target=version)

        return Response(
            GraphVersionReadSerializer(version).data,
            status=status.HTTP_201_CREATED,
        )

    def perform_update(self, serializer):
        version = serializer.instance
        previous_name, previous_description = version.name, version.description
        super().perform_update(serializer)
        org_id = self.get_active_org_id()
        # A rename is recorded as renamed with the old name, a description change as updated;
        # both are recorded when both changed, and nothing when nothing did.
        if version.name != previous_name:
            record_user_action(
                action=UserAction.RENAMED,
                org_id=org_id,
                target=version,
                previous_name=previous_name,
            )
        if version.description != previous_description:
            record_user_action(action=UserAction.UPDATED, org_id=org_id, target=version)
        if (version.name, version.description) == (previous_name, previous_description):
            mark_request_handled()

    @action(detail=False, methods=["get"], url_path="all")
    def all(self, request, *args, **kwargs):
        return self.list(request, *args, **kwargs)

    @action(detail=True, methods=["post"], url_path="restore")
    def restore(self, request, *args, **kwargs):
        input_serializer = RestoreVersionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        expected_save_version = input_serializer.validated_data["save_version"]

        version = self.get_object()
        # The trigger nodes land in this very flow, so Run on it decides.
        if self._snapshot_holds_trigger_nodes(version):
            trigger_node_access._assert_may_recreate_into(
                EntityPermissionResolver.for_request(request), version.graph
            )
        backup = request.query_params.get("backup", "").lower() == "true"
        # The restore writes the version's flow name back onto this same instance.
        previous_flow_name = version.graph.name
        result = GraphVersioningService().restore_version(
            version,
            expected_save_version=expected_save_version,
            backup=backup,
            user=request.user,
        )

        graph_id = result["graph_id"]
        new_save_version = Graph.objects.values("save_version").get(pk=graph_id)["save_version"]

        GraphEditNotifier.notify_graph_saved(
            graph_id=graph_id,
            new_save_version=new_save_version,
            user=request.user,
            saved_at=timezone.now().isoformat(),
        )
        # Recorded on the flow, whose content the restore always replaces, so always updated;
        # renamed before it when the version brought back another name. Not "restored" on
        # the version: that already means the version came back from the recycle bin.
        org_id = self.get_active_org_id()
        if version.graph.name != previous_flow_name:
            record_user_action(
                action=UserAction.RENAMED,
                org_id=org_id,
                target=version.graph,
                previous_name=previous_flow_name,
            )
        record_user_action(action=UserAction.UPDATED, org_id=org_id, target=version.graph)

        return Response(result, status=status.HTTP_200_OK)

    @action(detail=True, methods=["post"], url_path="create-graph")
    def create_graph(self, request, *args, **kwargs):
        # A flow made from a version is a copy of its flow: like copying the flow, it needs
        # View on that flow (the lookup) and Create on the type (the action map). The new
        # flow has no actions of its own yet: the Default Actions decide.
        version = self.get_object()
        if self._snapshot_holds_trigger_nodes(version):
            trigger_node_access.assert_user_may_recreate(request.user, version.graph.org_id)
        result = GraphVersioningService().create_graph_from_version(version, user=request.user)
        record_user_action(
            action=UserAction.CREATED,
            org_id=self.get_active_org_id(),
            target=Graph.objects.only(*fields_to_describe(Graph)).get(pk=result["graph_id"]),
        )
        return Response(result, status=status.HTTP_201_CREATED)

    @staticmethod
    def _snapshot_holds_trigger_nodes(version: GraphVersion) -> bool:
        # The stored snapshot, before any conversion: trigger node types and the
        # `nodes` layout are the same in every snapshot version.
        return TriggerNodeInspector.has_any_in_flow_entry(version.snapshot or {})

    @action(detail=True, methods=["get"], url_path="preview")
    def preview(self, request, *args, **kwargs):
        version = self.get_object()
        result = GraphVersioningService().preview_version(version, user=request.user)
        return Response(
            GraphVersionPreviewResponseSerializer(result, context={"request": request}).data,
            status=status.HTTP_200_OK,
        )


class PythonNodeViewSet(
    FlowNodeSaveLockViewSetMixin,
    SecretUseCheckedViewSetMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = PythonNode.objects.prefetch_related(*authorship_prefetches(), _STORAGE_ACCESS_ROWS)
    serializer_class = PythonNodeSerializer
    secret_use_check = check_python_node_write


class FileExtractorNodeViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = FileExtractorNode.objects.prefetch_related(
        *authorship_prefetches(), _STORAGE_ACCESS_ROWS
    )
    serializer_class = FileExtractorNodeSerializer


class KnowledgeNodeViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = KnowledgeNode.objects.select_related(
        "naive_search_config",
        "graph_basic_search_config",
        "graph_local_search_config",
        "graph_global_search_config",
        "graph_drift_search_config",
    ).prefetch_related(*authorship_prefetches())
    serializer_class = KnowledgeNodeWriteSerializer

    def get_serializer_class(self):
        if self.action in ("list", "retrieve"):
            return KnowledgeNodeReadSerializer
        return KnowledgeNodeWriteSerializer

    def perform_create(self, serializer):
        KnowledgeNodeValidator().validate_serializer(serializer)
        super().perform_create(serializer)

    def perform_update(self, serializer):
        KnowledgeNodeValidator().validate_serializer(serializer)
        super().perform_update(serializer)


class AudioTranscriptionNodeViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = AudioTranscriptionNode.objects.prefetch_related(
        *authorship_prefetches(), _STORAGE_ACCESS_ROWS
    )
    serializer_class = AudioTranscriptionNodeSerializer


class TaskNodeViewSet(
    FlowNodeSaveLockViewSetMixin,
    SecretUseCheckedViewSetMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {**CONTENT_FOLLOWS_ROOT_ACTION_MAP, "combine": Permission.READ}
    org_filter_path = "graph__org_id"
    queryset = TaskNode.objects.select_related("inline_surface").prefetch_related(
        *authorship_prefetches(),
        "surface_list",
        "inline_surface__python_tools",
        "inline_surface__mcp_tools",
        "inline_surface__storage_items",
        "inline_surface__knowledge__naive_search_config",
        "inline_surface__knowledge__graph_basic_search_config",
        "inline_surface__knowledge__graph_local_search_config",
        "inline_surface__knowledge__graph_global_search_config",
        "inline_surface__knowledge__graph_drift_search_config",
    )
    serializer_class = TaskNodeSerializer
    secret_use_check = check_task_node_write

    @extend_schema(
        responses={
            200: OpenApiResponse(
                response=SurfaceReadSerializer,
                description="Combined surface data merged from the node's "
                "attached surfaces and inline surface.",
            ),
            400: OpenApiResponse(description="Conflicting RAG configs."),
            403: OpenApiResponse(description="Caller lacks surfaces READ."),
        },
    )
    @action(detail=True, methods=["get"], url_path="combine")
    def combine(self, request, pk=None):
        node = self.get_object()
        # The combined view is the node's surface content, so it needs surfaces READ too.
        assert_org_permission(
            request.user, self.get_active_org_id(), ResourceType.SURFACES, Permission.READ
        )
        shown = NodeSurfaceService._combined_surface_shown_to(
            node, EntityPermissionResolver.for_request(request)
        )
        return Response(shown, status=status.HTTP_200_OK)


class AgentNodeViewSet(
    FlowNodeSaveLockViewSetMixin,
    SecretUseCheckedViewSetMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {**CONTENT_FOLLOWS_ROOT_ACTION_MAP, "combine": Permission.READ}
    org_filter_path = "graph__org_id"
    queryset = AgentNode.objects.select_related("inline_surface").prefetch_related(
        *authorship_prefetches(),
        "surface_list",
        "tasks",
        "tasks__context_tasks",
        "inline_surface__python_tools",
        "inline_surface__mcp_tools",
        "inline_surface__storage_items",
        "inline_surface__knowledge__naive_search_config",
        "inline_surface__knowledge__graph_basic_search_config",
        "inline_surface__knowledge__graph_local_search_config",
        "inline_surface__knowledge__graph_global_search_config",
        "inline_surface__knowledge__graph_drift_search_config",
    )
    serializer_class = AgentNodeSerializer
    secret_use_check = check_agent_node_write

    @extend_schema(
        responses={
            200: OpenApiResponse(
                response=SurfaceReadSerializer,
                description="Combined surface data merged from the node's "
                "attached surfaces and inline surface.",
            ),
            400: OpenApiResponse(description="Conflicting RAG configs."),
            403: OpenApiResponse(description="Caller lacks surfaces READ."),
        },
    )
    @action(detail=True, methods=["get"], url_path="combine")
    def combine(self, request, pk=None):
        node = self.get_object()
        # The combined view is the node's surface content, so it needs surfaces READ too.
        assert_org_permission(
            request.user, self.get_active_org_id(), ResourceType.SURFACES, Permission.READ
        )
        shown = NodeSurfaceService._combined_surface_shown_to(
            node, EntityPermissionResolver.for_request(request)
        )
        return Response(shown, status=status.HTTP_200_OK)


class AgentNodeTaskViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "agent_node__graph__org_id"
    entity_permission_kind = "flow"
    entity_permission_root_path = "agent_node__graph"
    queryset = AgentNodeTask.objects.all()
    serializer_class = AgentNodeTaskSerializer
    filter_backends = [DjangoFilterBackend]

    class AgentNodeTaskFilter(FilterSet):
        agent_node = _item_id_filter("agent_node_id")

    filterset_class = AgentNodeTaskFilter

    def _clean_and_save(self, serializer):
        instance = serializer.save()
        try:
            instance.full_clean()
        except ValidationError as error:
            raise serializers.ValidationError(
                error.message_dict if hasattr(error, "message_dict") else error.messages
            ) from error

    # Both save through `_clean_and_save`, not the mixin's own save, so they check the
    # parent themselves: a task goes only under an agent node of a flow in the active
    # org that the caller may Edit, and a PATCH cannot move it elsewhere.
    @transaction.atomic
    def perform_create(self, serializer):
        self._assert_parent_in_active_org(serializer)
        self._clean_and_save(serializer)

    @transaction.atomic
    def perform_update(self, serializer):
        self._assert_parent_in_active_org(serializer)
        self._clean_and_save(serializer)


class EdgeViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = Edge.objects.all()
    serializer_class = EdgeSerializer


class GraphSessionMessageFilter(FilterSet):
    session_id = NumberFilter(field_name="session_id", lookup_expr="exact")
    parent_subgraph_execution_id = filters.UUIDFilter(
        field_name="parent_subgraph_execution_id", lookup_expr="exact"
    )

    class Meta:
        model = GraphSessionMessage
        fields = ["session_id", "parent_subgraph_execution_id"]


class GraphSessionMessageReadOnlyViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, ReadOnlyModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    org_filter_path = "session__graph__org_id"
    entity_permission_kind = "flow"
    entity_permission_root_path = "session__graph"
    queryset = GraphSessionMessage.objects.all().order_by("id")
    serializer_class = GraphSessionMessageSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = GraphSessionMessageFilter

    def get_queryset(self):
        # The messages of a session hidden with its binned flow (Session.visible) are hidden too.
        qs = super().get_queryset().filter(session__in=Session.objects.visible())
        if not self.request.query_params.get("parent_subgraph_execution_id"):
            qs = qs.filter(parent_subgraph_execution_id__isnull=True)
        return qs


class RealtimeModelViewSet(
    OrgScopedHybridViewSetMixin, BuiltInWriteProtectedMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    global_visibility_q = Q(is_custom=False)
    custom_create_values = {"is_custom": True}
    queryset = RealtimeModel.objects.prefetch_related(*authorship_prefetches(last_edit=False))
    serializer_class = RealtimeModelSerializer


class RealtimeConfigModelViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    secret_use_check = check_realtime_config_write

    class RealtimeConfigFilter(filters.FilterSet):
        model_provider_id = filters.CharFilter(
            field_name="realtime_model__provider__id", lookup_expr="icontains"
        )

        class Meta:
            model = RealtimeConfig
            fields = [
                "custom_name",
                "realtime_model",
            ]

    queryset = RealtimeConfig.objects.select_related("api_key_secret").prefetch_related(
        *authorship_prefetches(last_edit=False)
    )
    serializer_class = RealtimeConfigSerializer

    filter_backends = [DjangoFilterBackend]
    filterset_class = RealtimeConfigFilter


class RealtimeTranscriptionModelViewSet(
    OrgScopedHybridViewSetMixin, BuiltInWriteProtectedMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    global_visibility_q = Q(is_custom=False)
    custom_create_values = {"is_custom": True}
    queryset = RealtimeTranscriptionModel.objects.prefetch_related(
        *authorship_prefetches(last_edit=False)
    )
    serializer_class = RealtimeTranscriptionModelSerializer


class RealtimeTranscriptionConfigModelViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    secret_use_check = check_realtime_transcription_config_write

    class RealtimeTranscriptionConfigFilter(filters.FilterSet):
        model_provider_id = filters.CharFilter(
            field_name="realtime_transcription_model__provider__id",
            lookup_expr="icontains",
        )

        class Meta:
            model = RealtimeTranscriptionConfig
            fields = [
                "custom_name",
                "realtime_transcription_model",
            ]

    queryset = RealtimeTranscriptionConfig.objects.select_related(
        "api_key_secret"
    ).prefetch_related(*authorship_prefetches(last_edit=False))
    serializer_class = RealtimeTranscriptionConfigSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = RealtimeTranscriptionConfigFilter


class RealtimeSessionItemViewSet(OrgScopedViewSetMixin, viewsets.ReadOnlyModelViewSet):
    """Realtime session items: conversation payloads, base64 audio included.

    An item follows the agent of its conversation, as the conversation does
    (`RealtimeAgentChatViewSet`): it is served only when the chat with its connection
    key belongs to an agent the caller may View; an item of a hidden agent, or of no
    chat, is not found.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    queryset = RealtimeSessionItem.objects.prefetch_related(*authorship_prefetches(last_edit=False))
    serializer_class = RealtimeSessionItemSerializer

    def get_queryset(self):
        viewable_agents = EntityPermissionResolver.for_request(self.request).accessible(
            kind_for("agent")
        )
        chat_of_a_viewable_agent = RealtimeAgentChat.objects.filter(
            connection_key=OuterRef("connection_key"),
            rt_agent_definition__agent_definition__in=viewable_agents.values("pk"),
        )
        return super().get_queryset().filter(Exists(chat_of_a_viewable_agent))


class RealtimeAgentDefinitionViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, viewsets.ModelViewSet
):
    """The realtime part of an agent follows the agent: reading needs View, any write Edit."""

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.AGENTS
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "agent_definition"
    org_filter_path = "agent_definition__org_id"
    queryset = RealtimeAgentDefinition.objects.all()
    serializer_class = RealtimeAgentDefinitionSerializer


class _RealtimeAgentChatFilter(FilterSet):
    rt_agent_definition = _item_id_filter("rt_agent_definition_id")


class RealtimeAgentChatViewSet(
    EntityPermissionQuerysetMixin, OrgScopedChildViewSetMixin, ReadOnlyModelViewSet
):
    """
    ViewSet for reading and deleting RealtimeAgentChat instances.

    Scoped through the chat's realtime agent definition to its agent
    definition's org. Chats whose rt_agent_definition is NULL (orphaned) are
    not visible — acceptable for chat history.

    A chat follows its agent: reading it needs View on the agent, deleting it Edit, and
    a chat of an agent the caller cannot view is not found.
    """

    rbac_resource_type = ResourceType.VOICE
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "rt_agent_definition__agent_definition"
    org_filter_path = "rt_agent_definition__agent_definition__org_id"
    queryset = RealtimeAgentChat.objects.all()
    serializer_class = RealtimeAgentChatSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = _RealtimeAgentChatFilter
    permission_classes = [IsAuthenticated, HasOrgPermission]

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        instance.delete()
        return Response({"detail": "Deleted successfully"}, status=status.HTTP_204_NO_CONTENT)

    @action(
        detail=False,
        methods=["post"],
        url_path="end",
        permission_classes=[IsSystemApiKeyAuthenticated],
        uses_organization_context=False,
    )
    @not_a_user_change
    def end(self, request):
        """Mark a RealtimeAgentChat as ended.

        Called server-to-server by the `realtime` service
        (`AgentChatEndClient.end_chat`) once a call or browser chat ends. That caller
        has no logged-in user/org context and identifies the target chat by
        its opaque `connection_key` alone, so this action cannot be scoped
        through `self.get_queryset()` (which requires an active org via
        `OrgContextService`/`X-Organization-Id`) the way `destroy`/`retrieve`
        are.
        """
        from django.utils import timezone

        connection_key = request.data.get("connection_key")
        if not connection_key:
            return Response(
                {"detail": "connection_key required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            chat = RealtimeAgentChat.objects.get(connection_key=connection_key)
        except RealtimeAgentChat.DoesNotExist:
            return Response({"detail": "Not found"}, status=status.HTTP_404_NOT_FOUND)

        # The first end wins: a repeated call must not overwrite the earlier, more
        # accurate duration and reason. Revoking again stays harmless and retries an
        # account whose first revocation failed.
        # The conditional UPDATE makes the check atomic across concurrent calls.
        end_reason = request.data.get("end_reason", RealtimeAgentChat.EndReason.COMPLETED)
        if end_reason not in RealtimeAgentChat.EndReason.values:
            logger.warning(
                "Unknown end_reason {!r} for realtime chat {}; storing 'error'",
                end_reason,
                chat.id,
            )
            end_reason = RealtimeAgentChat.EndReason.ERROR

        try:
            duration_seconds = float(request.data.get("duration_seconds"))
            if not math.isfinite(duration_seconds):
                duration_seconds = None
        except (TypeError, ValueError):
            duration_seconds = None

        try:
            RealtimeAgentChat.objects.filter(pk=chat.pk, ended_at__isnull=True).update(
                ended_at=timezone.now(),
                duration_seconds=duration_seconds,
                end_reason=end_reason,
            )
        except Exception:
            # Revoking the storage account matters more than the metadata.
            logger.exception("Failed to record the end of realtime chat {}", chat.id)
        finally:
            session_credential_service.revoke_for_realtime_chat(chat.id)

        return Response({"detail": "Updated"})


@extend_schema_view(bulk_delete=extend_schema(**OPENAI_REALTIME_CONFIG_BULK_DELETE_POST))
class OpenAIRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = OpenAIRealtimeConfigDeleteService
    secret_use_check = check_openai_realtime_config_write
    queryset = OpenAIRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = OpenAIRealtimeConfigSerializer


@extend_schema_view(bulk_delete=extend_schema(**ELEVENLABS_REALTIME_CONFIG_BULK_DELETE_POST))
class ElevenLabsRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = ElevenLabsRealtimeConfigDeleteService
    secret_use_check = check_elevenlabs_realtime_config_write
    queryset = ElevenLabsRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = ElevenLabsRealtimeConfigSerializer


@extend_schema_view(bulk_delete=extend_schema(**GEMINI_REALTIME_CONFIG_BULK_DELETE_POST))
class GeminiRealtimeConfigViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    BulkDeleteActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_action_map = {**DEFAULT_ACTION_MAP, "bulk_delete": Permission.DELETE}
    delete_service_class = GeminiRealtimeConfigDeleteService
    secret_use_check = check_gemini_realtime_config_write
    queryset = GeminiRealtimeConfig.objects.prefetch_related(*authorship_prefetches())
    serializer_class = GeminiRealtimeConfigSerializer


class _RealtimeChannelFilter(FilterSet):
    realtime_agent_definition = _item_id_filter("realtime_agent_definition_id")

    class Meta:
        model = RealtimeChannel
        # realtime_agent is read-only for writes (serializer), but stays filterable so a
        # stranded legacy row can still be located, and so an existing `?realtime_agent=`
        # caller keeps getting a filtered result instead of the whole org's channels.
        fields = [
            "realtime_agent",
            "realtime_agent_definition",
            "channel_type",
            "is_enabled",
            "token",
        ]


class RealtimeChannelViewSet(
    _OptionalOwnerEntityPermissionMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    """Voice channels of the active organization.

    A channel that answers as an agent (`realtime_agent_definition`) follows that agent
    (`_OptionalOwnerEntityPermissionMixin`): reading it needs View on the agent, any write
    and a restore from the bin Edit, and a channel of an agent the caller cannot view is
    not found. Pointing a channel at an agent, or at another one, needs Edit on it, and
    the field answers an agent the caller cannot view like a missing one. A channel that
    answers as no agent is decided by the resource-type check alone.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]

    rbac_resource_type = ResourceType.VOICE
    rbac_action_map = {**DEFAULT_ACTION_MAP, **RECYCLE_BIN_ACTION_MAP}
    recycle_bin_resource_key = RecycleBinSource.REALTIME_CHANNEL
    owner_kind = "agent"
    owner_path = "realtime_agent_definition__agent_definition"

    queryset = RealtimeChannel.objects.select_related("twilio").prefetch_related(
        *authorship_prefetches()
    )
    serializer_class = RealtimeChannelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = _RealtimeChannelFilter

    @extend_schema(**REALTIME_CHANNEL_LOOKUP_BY_TOKEN_GET)
    @action(
        detail=False,
        methods=["get"],
        url_path="lookup-by-token",
        permission_classes=[IsSystemApiKeyAuthenticated],
        uses_organization_context=False,
    )
    def lookup_by_token(self, request):
        """Resolve a channel by its unique `token`, unscoped by org.

        Used only by the `realtime` service to route an inbound
        Twilio call (POST /voice/{token}) to the right agent — that caller has
        no logged-in user and cannot supply `X-Organization-Id`. The token
        itself (an unguessable UUID) is the lookup/authorization key, so the
        normal `HasOrgPermission` + `OrgScopedViewSetMixin.get_queryset` org
        filter is deliberately bypassed here.

        A found channel still passes run admission in its own organization: a
        refused call answers 409, which the realtime service treats as no
        channel and drops.
        """
        raw_token = request.query_params.get("token")
        if not raw_token:
            return Response({"error": "token is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            token = uuid.UUID(str(raw_token))
        except (ValueError, AttributeError, TypeError):
            return Response(status=status.HTTP_404_NOT_FOUND)

        channel = (
            RealtimeChannel.enabled_objects.select_related("twilio").filter(token=token).first()
        )
        if channel is None:
            return Response(status=status.HTTP_404_NOT_FOUND)
        assert_run_admitted(RunSubject(RunKind.VOICE_CHANNEL, channel.pk, channel.org_id))
        return Response(RealtimeChannelInternalSerializer(channel).data)


class TwilioChannelViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedChildViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    org_filter_path = "channel__org_id"
    secret_use_check = check_twilio_channel_write
    queryset = TwilioChannel.objects.select_related("channel")
    rbac_resource_type = ResourceType.VOICE
    rbac_action_map = {**DEFAULT_ACTION_MAP, "phone_numbers": Permission.READ}
    serializer_class = TwilioChannelSerializer

    def create(self, request, *args, **kwargs):
        channel_id = request.data.get("channel")
        instance = TwilioChannel.objects.filter(channel_id=channel_id).first()
        if instance:
            serializer = self.get_serializer(instance, data=request.data)
            serializer.is_valid(raise_exception=True)
            # The row was found without org scoping: another org's channel must be a
            # 404 before the secret check can answer with anything else.
            self._assert_parent_in_active_org(serializer)
            # Overwriting an existing channel on POST is an update in disguise; the
            # action map only gates CREATE for this view's "create" action.
            assert_org_permission(
                request.user,
                self.get_active_org_id(),
                self.rbac_resource_type,
                Permission.UPDATE,
            )
            self.run_secret_use_check(instance, serializer.validated_data)
            serializer.save()
            return Response(serializer.data, status=status.HTTP_200_OK)
        return super().create(request, *args, **kwargs)

    @extend_schema(**TWILIO_CHANNEL_PHONE_NUMBERS_GET)
    @action(detail=False, methods=["get"], url_path="phone-numbers")
    def phone_numbers(self, request, pk=None):
        """Return the incoming phone numbers of the Twilio account named by `sid`."""

        sid = request.query_params.get("sid")
        auth_token_secret_id = request.query_params.get("auth_token_secret_id")

        if not sid or not auth_token_secret_id:
            return Response(
                {"error": "Both 'sid' and 'auth_token_secret_id' query parameters are required"},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            TwilioService().validate_account_sid(sid)
        except TwilioServiceError as e:
            return Response({"error": e.message}, status=e.status_code)

        # The id is client input: validate it against the active org first, so a
        # foreign or unknown id is a 400 rather than a failed stored-reference
        # resolution (500).
        secret_input = TwilioAuthTokenSecretSerializer(
            data={"auth_token_secret_id": auth_token_secret_id},
            context={"request": request},
        )
        if not secret_input.is_valid():
            return Response(
                {"error": str(secret_input.errors["auth_token_secret_id"][0])},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            auth_token = secret_resolver.resolve(
                secret_id=secret_input.validated_data["auth_token_secret_id"].pk,
                org_id=resolve_active_org_id(request),
                context="TwilioChannel.auth_token",
            )
            numbers = TwilioService().get_phone_numbers(sid, auth_token)
        except TwilioServiceError as e:
            return Response({"error": e.message}, status=e.status_code)

        return Response({"results": numbers})


class _ConversationRecordingFilter(FilterSet):
    rt_agent_chat = _item_id_filter("rt_agent_chat_id")

    class Meta:
        model = ConversationRecording
        fields = ["rt_agent_chat", "recording_type"]


class ConversationRecordingViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedChildViewSetMixin,
    mixins.CreateModelMixin,
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """
    Scoped through the recording's chat -> realtime agent to its agent's org
    (mirrors RealtimeAgentChatViewSet's scoping). Recordings whose chat has no
    rt_agent (orphaned) are not visible — same accepted trade-off as chat history.

    `create` is reserved for the `realtime` service
    (`voice_call_service._post_recording`), authenticated with a `key_type=SYSTEM`
    API key, once a call ends; any other caller gets 403. That caller has no
    `X-Organization-Id` and identifies its target purely by the opaque
    `connection_key`, so the SYSTEM key itself is the authorization check — same
    trust model as `RealtimeAgentChatViewSet.end`. The serializer resolves the
    chat and checks the file.

    For every other action a recording follows the agent of its chat: reading it needs
    View on the agent, deleting it Edit, and a recording of an agent the caller cannot
    view is not found.
    """

    queryset = ConversationRecording.objects.all()
    serializer_class = ConversationRecordingSerializer
    parser_classes = [MultiPartParser, FormParser]
    filter_backends = [DjangoFilterBackend]
    filterset_class = _ConversationRecordingFilter
    rbac_resource_type = ResourceType.VOICE
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    entity_permission_kind = "agent"
    entity_permission_root_path = "rt_agent_chat__rt_agent_definition__agent_definition"
    org_filter_path = "rt_agent_chat__rt_agent_definition__agent_definition__org_id"

    permission_classes = [IsAuthenticated, HasOrgPermission]

    def get_permissions(self):
        # Alone, as IsSystemApiKeyAuthenticated requires: HasOrgPermission needs an
        # active org the realtime service never sends.
        if self.action == "create":
            return [IsSystemApiKeyAuthenticated()]
        return super().get_permissions()

    def perform_create(self, serializer):
        # Skips the mixin's parent-org check: the SYSTEM key has no active org.
        file = serializer.validated_data["file"]
        serializer.save(file_size=file.size, audio_format="wav")


def _load_realtime_voices() -> dict:
    import json
    from pathlib import Path

    path = Path(__file__).parent.parent / "static" / "realtime_voices.json"
    with path.open(encoding="utf-8") as f:
        return json.load(f)


_REALTIME_VOICES = _load_realtime_voices()


class RealtimeVoicesView(generics.GenericAPIView):
    """Return static list of available voices per realtime provider."""

    # Response body is a static constant (loaded from realtime_voices.json
    # at import time) — no DB access, no queryset to scope.
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    action = "retrieve"

    def get(self, request, *args, **kwargs):
        return Response(_REALTIME_VOICES)


class StartNodeModelViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = StartNode.objects.prefetch_related(*authorship_prefetches())
    serializer_class = StartNodeSerializer


class EndNodeModelViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = EndNode.objects.prefetch_related(*authorship_prefetches())
    serializer_class = EndNodeSerializer


class SubGraphNodeModelViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = SubGraphNode.objects.prefetch_related(
        *authorship_prefetches(),
        # The referenced flow renders through GraphLightSerializer, author and last edit.
        *authorship_prefetches("subgraph"),
    )
    serializer_class = SubGraphNodeSerializer


class DecisionTableNodeModelViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = DecisionTableNode.objects.prefetch_related(*authorship_prefetches())
    serializer_class = DecisionTableNodeSerializer
    filter_backends = [_FlowContentFilterBackend]
    filterset_fields = ["graph"]

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        """Create a DecisionTableNode along with nested ConditionGroups and Conditions."""
        node, _ = self._create_or_update_node(data=request.data)
        return Response(self.get_serializer(node).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        """
        Update a DecisionTableNode along with nested ConditionGroups and Conditions.
        Supports partial updates (PATCH).
        """
        partial = kwargs.pop("partial", False)
        instance = self.get_object()
        incoming_hash = request.data.get("content_hash")
        if incoming_hash is not None:
            instance._expected_hash = incoming_hash
        node, _ = self._create_or_update_node(data=request.data, instance=instance, partial=partial)
        return Response(self.get_serializer(node).data, status=status.HTTP_200_OK)

    def _create_or_update_node(self, data, instance=None, partial=False):
        """
        Create or update a DecisionTableNode with nested groups.
        """
        data = data.copy()
        condition_groups_data = data.pop("condition_groups", None)

        # One tracker spans the node and its condition groups, which are written
        # outside the serializer, so a groups-only change still edits the node.
        last_edit_tracker = LastEditTracker(self.request.user)
        node_serializer = self.get_serializer(
            instance,
            data=data,
            partial=partial,
            context={
                **self.get_serializer_context(),
                LAST_EDIT_TRACKER_CONTEXT_KEY: last_edit_tracker,
            },
        )
        node_serializer.is_valid(raise_exception=True)
        # Saved here, not in perform_create / perform_update, so the parent flow is
        # checked here: Edit on the flow the node goes into or moves to.
        self._assert_parent_in_active_org(node_serializer)
        node = node_serializer.save()

        # Org isolation: each condition group's next_node_id must reference a node
        # in this decision table's own graph (⇒ same org). Condition groups are
        # created here rather than by the serializer (they're popped from `data`
        # before validation), so the same same-graph check the serializer applies
        # to default_next_node_id / next_error_node_id is enforced here too. A
        # cross-graph, cross-org, or non-existent id is rejected identically
        # ("Invalid pk ..."), so existence never leaks
        for group in condition_groups_data or []:
            assert_node_ref_in_graph(
                group.get("next_node_id"), node.graph, "condition_groups.next_node_id"
            )

        # If PATCH and no condition_groups provided, skip nested updates
        if not (partial and condition_groups_data is None):
            # Delete existing groups and conditions (for update)
            if instance:
                self._delete_existing_groups(node)

            # Create new groups and conditions
            if condition_groups_data:
                self._create_condition_groups(node, condition_groups_data)

        last_edit_tracker.finish()
        return node, condition_groups_data

    def _delete_existing_groups(self, node: DecisionTableNode):
        """
        Delete all ConditionGroups and related Conditions for a given DecisionTableNode.
        """
        Condition.objects.filter(condition_group__decision_table_node=node).delete()
        ConditionGroup.objects.filter(decision_table_node=node).delete()

    def _create_condition_groups(self, node: DecisionTableNode, groups_data: list[dict]):
        """
        Create ConditionGroups and nested Conditions for a DecisionTableNode.
        """
        for group_data in groups_data:
            group_fields = {
                k: v for k, v in group_data.items() if k in CONDITION_GROUP_INPUT_FIELDS
            }
            group = ConditionGroup.objects.create(decision_table_node=node, **group_fields)

            for cond_data in group_data.get("conditions", []):
                condition_fields = {
                    k: v for k, v in cond_data.items() if k in CONDITION_INPUT_FIELDS
                }
                Condition.objects.create(condition_group=group, **condition_fields)

            # Re-save group so its hash includes the newly created conditions
            group.save()

        # Re-save node so its hash includes the updated group hashes
        node.save()


@extend_schema_view(
    export_jobs=extend_schema(request=ClassificationDecisionTableExportJobCreateSerializer),
)
class ClassificationDecisionTableNodeModelViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ExportJobActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {
        **CONTENT_FOLLOWS_ROOT_ACTION_MAP,
        "export_jobs": Permission.EXPORT,
        "explain": Permission.READ,
        "explanations": Permission.UPDATE,
    }
    org_filter_path = "graph__org_id"
    queryset = ClassificationDecisionTableNode.objects.select_related(
        "pre_python_code", "post_python_code"
    ).prefetch_related(
        linked_secrets_prefetch("pre_python_code"),
        linked_secrets_prefetch("post_python_code"),
        *authorship_prefetches(),
        f"pre_{_STORAGE_ACCESS_ROWS}",
        f"post_{_STORAGE_ACCESS_ROWS}",
    )
    serializer_class = ClassificationDecisionTableNodeSerializer
    filter_backends = [_FlowContentFilterBackend]
    filterset_fields = ["graph"]
    export_job_definition = export_definition(
        TransferJob.MainEntity.CLASSIFICATION_DECISION_TABLE_NODE
    )
    export_job_request_serializer_class = ClassificationDecisionTableExportJobCreateSerializer

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._node_service = ClassificationDecisionTableNodeService()
        self._explain_service = CdtExplainService()

    @transaction.atomic
    def create(self, request, *args, **kwargs):
        node = self._create_or_update(request)
        return Response(self.get_serializer(node).data, status=status.HTTP_201_CREATED)

    @transaction.atomic
    def update(self, request, *args, **kwargs):
        partial = kwargs.pop("partial", False)
        node = self._create_or_update(request, self.get_object(), partial=partial)
        return Response(self.get_serializer(node).data, status=status.HTTP_200_OK)

    def _create_or_update(self, request, instance=None, *, partial: bool = False):
        # `get_serializer` narrows the `graph` field: a flow the caller cannot view fails
        # there like a missing one. The flow the node goes into needs Edit.
        node_data, children = self._node_service._split_children(request.data)
        serializer = self.get_serializer(instance, data=node_data, partial=partial)
        serializer.is_valid(raise_exception=True)
        self._assert_parent_in_active_org(serializer)
        node, _ = self._node_service.create_or_update(
            serializer, children, partial=partial, request=request
        )
        return node

    @extend_schema(
        request=CdtExplainRequestSerializer,
        responses={200: CdtExplainResponseSerializer},
        description=(
            "Generate plain-language explanations of one or more steps of this "
            "Classification Decision Table. Send a single block to explain one step, "
            "or every block to explain them all. Step content is read from the request "
            "body, not the database, so unsaved panel edits are explained as shown."
        ),
    )
    # Flows READ and no throttle, by design: the LLM spend of this action waits for the
    # org-wide LLM budget. See `FlowAssistantSendMessageView` in flow_assistant_views.py.
    @action(detail=True, methods=["post"], url_path="explain")
    @reads_only
    def explain(self, request, pk=None):
        serializer = CdtExplainRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        # The service looks the node up in the org alone; a node of a flow the caller
        # cannot view is refused here with the service's own answer for a missing node.
        if not self.get_queryset().filter(pk=pk).exists():
            raise ClassificationDecisionTableNodeNotFoundError(pk)

        result = self._explain_service.explain(
            pk=pk,
            org_id=self.get_active_org_id(),
            llm_config_id=data["llm_config"],
            table=data["table"],
            blocks=data["blocks"],
            user=request.user,
        )
        return Response(
            {"explanations": result.explanations, "failures": result.failures},
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=CdtExplanationsSaveRequestSerializer,
        responses={200: CdtExplanationsSaveResponseSerializer},
        description=(
            "Replace this node's stored step explanations (`metadata.explanations`) and "
            "nothing else on it. `{}` clears them. Versioned like the flow bulk save: a "
            "stale `save_version` is a 409 with the bulk-save conflict body, and a "
            "success returns the flow's new `save_version`."
        ),
    )
    @action(detail=True, methods=["put"], url_path="explanations")
    def explanations(self, request, pk=None):
        serializer = CdtExplanationsSaveRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        result = self._node_service.save_explanations(
            self.get_object(),
            explanations=data["explanations"],
            expected_save_version=data["save_version"],
            user=request.user,
        )
        return Response(
            {"explanations": result.explanations, "save_version": result.save_version},
            status=status.HTTP_200_OK,
        )


@extend_schema_view(
    copy=extend_schema(**MCP_TOOL_COPY_POST),
    list=extend_schema(parameters=[TOOL_ORDERING_PARAMETER]),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class McpToolViewSet(
    SecretUseCheckedViewSetMixin,
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    _ItemBulkDeleteToRecycleBinMixin,
    RecycleBinActionsMixin,
    RoleAccessActionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    entity_permission_kind = "mcp_tool"
    recycle_bin_resource_key = RecycleBinSource.MCP_TOOL
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "copy": Permission.CREATE,
        "bulk_delete": Permission.DELETE,
        "usage": Permission.READ,
        "usage_detail": Permission.READ,
        "favorite": Permission.READ,
        "export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
        "role_access": Permission.READ,
    }
    export_job_definition = export_definition(TransferJob.MainEntity.MCP_TOOL)
    # Copy stays ungated on purpose: the copy keeps the source's auth secret and
    # transport, and any later edit of the copy goes through the secret Use check.
    copy_service_class = McpToolCopyService
    copy_serializer_class = McpToolSerializer
    secret_use_check = check_mcp_tool_write

    queryset = McpTool.objects.select_related("auth_secret").prefetch_related(
        "labels", *authorship_prefetches()
    )
    serializer_class = McpToolSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_class = McpToolFilter

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.MCP_TOOL)

    def get_queryset(self):
        # Only a user has favorites; any other caller (a plugin service account,
        # the system API key) sees none rather than a filter on a non-user.
        author = resolve_author(self.request.user)
        is_favorite = (
            Exists(McpToolFavorite.objects.filter(user=author, tool=OuterRef("pk")))
            if author is not None
            else Value(False)
        )
        queryset = super().get_queryset().annotate(is_favorite=is_favorite)
        ordering = ["-id"]
        if self.request.query_params.get("ordering") == "favorite":
            ordering = ["-is_favorite", "-id"]
        return queryset.order_by(*ordering)

    def get_permissions(self):
        permissions = super().get_permissions()
        # A favorite belongs to a person.
        if self.action == "favorite":
            return [*permissions, DenyPluginCredential()]
        return permissions

    @extend_schema(methods=["POST"], **MCP_TOOL_FAVORITE_POST)
    @extend_schema(methods=["DELETE"], **MCP_TOOL_FAVORITE_DELETE)
    @action(detail=True, methods=["post", "delete"], url_path="favorite")
    def favorite(self, request, pk=None):
        tool = self.get_object()
        if request.method == "POST":
            McpToolFavorite.objects.get_or_create(user=request.user, tool=tool)
        else:
            McpToolFavorite.objects.filter(user=request.user, tool=tool).delete()
        return Response(status=status.HTTP_200_OK)

    def update(self, request, *args, **kwargs):
        # PUT is a full-replace: any concrete field missing from the body is
        # explicitly back-filled with its model default (or None) so a bare
        # PUT clears unspecified fields instead of silently keeping stale
        # values. This must NOT run for PATCH — partial_update overrides it
        # below so a partial body (e.g. {"labels": [...]}) isn't forced
        # through this full-replace path and doesn't get its other required
        # fields nulled out.
        instance = self.get_object()
        data = request.data.copy()
        for field in self.serializer_class.Meta.model._meta.get_fields():
            if field.concrete and field.name not in data:
                default = getattr(field, "default", None)
                data[field.name] = default if default != NOT_PROVIDED else None
        serializer = self.get_serializer(instance, data=data)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        return Response(serializer.data)

    @extend_schema(**MCP_TOOL_BULK_DELETE_POST)
    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        return self._bulk_delete_to_recycle_bin(request)

    @extend_schema(**MCP_TOOL_USAGE_POST)
    @action(detail=False, methods=["post"], url_path="usage")
    @reads_only
    def usage(self, request):
        return self._usage_response(request, McpTool)

    @extend_schema(**MCP_TOOL_USAGE_DETAIL_GET)
    @action(detail=True, methods=["get"], url_path="usage-detail")
    def usage_detail(self, request, pk=None):
        return self._usage_detail_response(pk, get_mcp_tool_usage_detail, "McpTool")

    @extend_schema(**MCP_TOOL_IMPORT_POST)
    @action(detail=False, methods=["post"], url_path="import")
    def import_entity(self, request):
        file_serializer = ImportRequestSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        vd = file_serializer.validated_data
        data = self.import_export_service.import_entity(
            vd["file"],
            user=request.user,
            settings=ImportSettings(import_labels=vd["import_labels"]),
            org_id=self.get_active_org_id(),
        )
        return Response(data, status=status.HTTP_200_OK)


class GraphOrganizationViewSet(
    _FlowContentViewSetMixin, OrgScopedChildViewSetMixin, viewsets.ReadOnlyModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    org_filter_path = "graph__org_id"
    queryset = GraphOrganization.objects.all()
    serializer_class = GraphOrganizationSerializer


# TODO refactor to use user_variable for persistent variables
class GraphOrganizationUserViewSet(
    _FlowContentViewSetMixin, OrgScopedChildViewSetMixin, viewsets.ReadOnlyModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    org_filter_path = "graph__org_id"
    queryset = GraphOrganizationUser.objects.all()
    serializer_class = GraphOrganizationUserSerializer


@extend_schema_view(
    create=extend_schema(**WEBHOOK_TRIGGER_NODE_CREATE),
    update=extend_schema(**WEBHOOK_TRIGGER_NODE_UPDATE),
    partial_update=extend_schema(**WEBHOOK_TRIGGER_NODE_PARTIAL_UPDATE),
)
class WebhookTriggerNodeViewSet(
    FlowNodeSaveLockViewSetMixin,
    SecretUseCheckedViewSetMixin,
    TriggerNodeUsePermissionMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = WebhookTriggerNode.objects.select_related("webhook_trigger").prefetch_related(
        *authorship_prefetches(),
        # The read serializer nests the trigger with its author and last edit.
        *authorship_prefetches("webhook_trigger"),
        _STORAGE_ACCESS_ROWS,
    )
    serializer_class = WebhookTriggerNodeSerializer
    secret_use_check = check_webhook_trigger_node_write
    filter_backends = [_FlowContentFilterBackend]
    filterset_fields = ["graph", "node_name", "webhook_trigger__path"]

    def get_serializer_class(self):
        if self.action in ["list", "retrieve"]:
            return WebhookTriggerNodeReadSerializer
        return WebhookTriggerNodeSerializer


@extend_schema_view(
    create=extend_schema(**WEBHOOK_TRIGGER_CREATE),
    update=extend_schema(**WEBHOOK_TRIGGER_UPDATE),
    partial_update=extend_schema(**WEBHOOK_TRIGGER_PARTIAL_UPDATE),
)
class WebhookTriggerViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.WEBHOOKS
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        "flows_using_trigger": Permission.READ,
        # Changes which URLs reach the trigger, so it is permitted like an update.
        "stop_legacy_url": Permission.UPDATE,
        **RECYCLE_BIN_ACTION_MAP,
    }
    recycle_bin_resource_key = RecycleBinSource.WEBHOOK_TRIGGER
    # Ordered: without it Postgres lists an edited row last, so a trigger would change
    # places in the list each time it is switched or saved.
    queryset = (
        WebhookTrigger.objects.select_related("auth", "auth__secret")
        .prefetch_related(*authorship_prefetches())
        .order_by("id")
    )
    serializer_class = WebhookTriggerNestedSerializer
    secret_use_check = check_webhook_trigger_write
    filter_backends = [DjangoFilterBackend]
    filterset_class = WebhookTriggerFilter
    # The flows action names at most this many flows; `flow_count` is always the total.
    flows_using_trigger_limit = 50

    # Both overrides save without calling super(): the serializer stamps the org and
    # author itself, so the secret Use check is run here rather than by the mixin's
    # perform_create / perform_update.
    def perform_create(self, serializer):
        self.run_secret_use_check(None, serializer.validated_data)
        serializer.save()

    def update(self, request, *args, **kwargs):
        # Also serves partial_update. Re-keying or re-pathing a trigger
        # that nodes are attached to can bring them live (and Telegram `auth_kind`
        # re-registers every attached node), so it needs Run on every flow using it,
        # like editing the nodes. Checked after get_object (another org's trigger
        # stays a 404) and before any body-dependent check, so a caller without Run
        # always gets the same 403.
        instance = self.get_object()
        trigger_node_access.assert_may_edit_shared_webhook(request.user, instance)
        return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
        self.run_secret_use_check(serializer.instance, serializer.validated_data)
        serializer.save()

    @extend_schema(**WEBHOOK_TRIGGER_STOP_LEGACY_URL_POST)
    @action(detail=True, methods=["post"], url_path="stop-legacy-url")
    def stop_legacy_url(self, request, pk=None):
        """Stop the trigger answering on its old one-segment URL; a no-op once stopped."""
        trigger = self.get_object()
        # Like update(): ending a URL decides whether the attached nodes receive deliveries.
        trigger_node_access.assert_may_edit_shared_webhook(request.user, trigger)
        if WebhookTriggerService().stop_legacy_url(trigger):
            record_last_edit(trigger, request.user)
            record_user_action(action=UserAction.UPDATED, org_id=trigger.org_id, target=trigger)
            # The prefetched last edit predates this one; as DRF's update() does, drop it.
            trigger._prefetched_objects_cache = {}
            # Bots registered before the upgrade still call the old URL, and nothing else
            # moves them: point them at the new one, which the webhook service always serves.
            warning = TelegramTriggerService().reregister_trigger_nodes(
                trigger, saved_change="Stopping the old URL"
            )
            if warning:
                # Read by the serializer's to_representation, as after a rename.
                trigger._telegram_registration_warning = warning
        else:
            mark_request_handled()
        return Response(self.get_serializer(trigger).data)

    @extend_schema(**WEBHOOK_TRIGGER_FLOWS_GET)
    @action(detail=True, methods=["get"], url_path="flows")
    def flows_using_trigger(self, request, pk=None):
        """Return the flows whose trigger nodes make updating this trigger need Run on them."""
        graphs = TriggerNodeInspector.graphs_attached_to_webhook_trigger(self.get_object())
        # Names of related flows are always shown; the id only of a flow the caller
        # may view.
        rows = (
            EntityPermissionResolver.for_request(request)
            .with_actions(kind_for("flow"), graphs)
            .order_by("name", "id")
            .values_list("id", "name", _MASK_ANNOTATION)[: self.flows_using_trigger_limit]
        )
        flows = [
            _shown_reference(flow_id, name, viewable=bool(mask & Permission.READ))
            for flow_id, name, mask in rows
        ]
        payload = {"flow_count": graphs.count(), "flows": flows}
        return Response(WebhookTriggerFlowsSerializer(payload).data)


@extend_schema_view(
    create=extend_schema(**TELEGRAM_TRIGGER_NODE_WRITE),
    update=extend_schema(**TELEGRAM_TRIGGER_NODE_WRITE),
    partial_update=extend_schema(**TELEGRAM_TRIGGER_NODE_WRITE),
)
# NOTE: no FlowNodeSaveLockViewSetMixin. The node's post_save calls the Telegram API
# before returning, which must not run inside a transaction holding the flow's lock.
class TelegramTriggerNodeViewSet(
    SecretUseCheckedViewSetMixin,
    TriggerNodeUsePermissionMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {
        **CONTENT_FOLLOWS_ROOT_ACTION_MAP,
        "webhook_info": Permission.READ,
        "register_webhook": Permission.UPDATE,
    }
    org_filter_path = "graph__org_id"
    queryset = TelegramTriggerNode.objects.select_related("webhook_trigger").prefetch_related(
        "fields",
        *authorship_prefetches(),
        # The read serializer nests the trigger with its author and last edit.
        *authorship_prefetches("webhook_trigger"),
    )
    serializer_class = TelegramTriggerNodeSerializer
    secret_use_check = check_telegram_trigger_node_write

    def get_serializer_class(self):
        if self.action in ["list", "retrieve"]:
            return TelegramTriggerNodeReadSerializer
        return TelegramTriggerNodeSerializer

    @extend_schema(**TELEGRAM_TRIGGER_NODE_WEBHOOK_INFO_GET)
    @action(detail=True, methods=["get"], url_path="webhook-info")
    def webhook_info(self, request, pk=None):
        webhook_status = TelegramTriggerService().get_webhook_status(self.get_object())
        return Response(TelegramWebhookInfoSerializer(webhook_status).data)

    @extend_schema(**TELEGRAM_TRIGGER_NODE_REGISTER_WEBHOOK_POST)
    @action(detail=True, methods=["post"], url_path="register-webhook")
    def register_webhook(self, request, pk=None):
        webhook_status = TelegramTriggerService().register_webhook_explicitly(self.get_object())
        return Response(TelegramWebhookInfoSerializer(webhook_status).data)


@extend_schema_view(
    create=extend_schema(**SCHEDULE_TRIGGER_NODE_WRITE),
    update=extend_schema(**SCHEDULE_TRIGGER_NODE_WRITE),
    partial_update=extend_schema(**SCHEDULE_TRIGGER_NODE_WRITE),
)
class ScheduleTriggerNodeViewSet(
    TriggerNodeUsePermissionMixin,
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = ScheduleTriggerNode.objects.prefetch_related(*authorship_prefetches())
    serializer_class = ScheduleTriggerNodeSerializer
    filter_backends = [_FlowContentFilterBackend]
    filterset_fields = ["graph", "is_active", "run_mode"]


class GraphNoteViewSet(
    _FlowContentViewSetMixin,
    OrgScopedChildViewSetMixin,
    LastEditDestroyViewSetMixin,
    ContentHashPreconditionMixin,
    ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = CONTENT_FOLLOWS_ROOT_ACTION_MAP
    org_filter_path = "graph__org_id"
    queryset = GraphNote.objects.prefetch_related(*authorship_prefetches())
    serializer_class = GraphNoteSerializer


class BaseLabelViewSet(OrgScopedViewSetMixin, viewsets.ModelViewSet):
    """Shared behavior for the three independent label trees — Flow labels
    (`LabelViewSet`), Tool labels (`ToolLabelViewSet`) and agent groups
    (`AgentLabelViewSet`, flat, shared by agents and shared surfaces). Each tree is a
    disjoint subset of `Label` partitioned by `Label.scope`; concrete
    subclasses set `label_scope` and a `queryset` pre-filtered to it.
    """

    rbac_action_map = {**DEFAULT_ACTION_MAP}
    serializer_class = LabelSerializer
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["name", "parent"]
    label_scope: str = None

    def perform_create(self, serializer):
        # Never trust client-supplied scope — the URL/viewset is the only
        # source of truth for which label tree a new row joins.
        serializer.save(
            org_id=self.get_active_org_id(),
            created_by=resolve_author(self.request.user),
            scope=self.label_scope,
        )

    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        labels = list(queryset)

        # Build paths in memory (one extra lightweight query) to avoid N+1
        # and to correctly resolve parents that may be filtered out. Scoped to
        # the active org and this tree's scope (a label tree never crosses
        # orgs or the Flow, Tool and agent-group scopes).
        id_to_row = {
            row["id"]: row
            for row in Label.objects.filter(
                org_id=self.get_active_org_id(), scope=self.label_scope
            ).values("id", "parent_id", "name")
        }

        def full_path_key(label):
            parts = []
            visited = set()
            current_id = label.id
            while current_id is not None:
                if current_id in visited:
                    # Stored cycle (self-parent or parent loop) — stop
                    # walking rather than looping forever.
                    break
                visited.add(current_id)
                row = id_to_row.get(current_id)
                if row is None:
                    break
                parts.append(row["name"])
                current_id = row["parent_id"]
            return "/".join(reversed(parts))

        full_paths = {label.id: full_path_key(label) for label in labels}
        labels.sort(key=lambda label: natural_sort_key(full_paths[label.id]))

        context = self.get_serializer_context()
        context["full_paths"] = full_paths

        page = self.paginate_queryset(labels)
        if page is not None:
            serializer = self.get_serializer(page, many=True, context=context)
            return self.get_paginated_response(serializer.data)

        return Response(self.get_serializer(labels, many=True, context=context).data)


class LabelViewSet(BaseLabelViewSet):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    label_scope = Label.Scope.FLOW
    queryset = Label.objects.filter(scope=Label.Scope.FLOW)


class ToolLabelViewSet(BaseLabelViewSet):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    label_scope = Label.Scope.TOOL
    queryset = Label.objects.filter(scope=Label.Scope.TOOL)


class AgentLabelViewSet(BaseLabelViewSet):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.AGENTS
    label_scope = Label.Scope.AGENT
    queryset = Label.objects.filter(scope=Label.Scope.AGENT)


class SecretViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    RoleAccessActionMixin,
    mixins.ListModelMixin,
    mixins.CreateModelMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    viewsets.GenericViewSet,
):
    """Create / read / delete, and change a value in place — a Secret's name is immutable.

    Closed to USER and SYSTEM API keys; a plugin service account passes when its
    declared access grants the action. No caller ever reads a value back.

    Each secret is checked per item: only the secrets the caller may View are listed,
    read or reported in `usage`, changing one's value needs Edit on it (and Run on
    every flow whose trigger nodes authenticate with it) and deleting one needs Delete
    on it.
    """

    permission_classes = [IsAuthenticated, DenyPersonalAndSystemApiKeys, HasOrgPermission]
    rbac_resource_type = ResourceType.SECRETS
    entity_permission_kind = "secret"
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "usage": Permission.READ,
        "role_access": Permission.READ,
        "value": Permission.UPDATE,
    }
    recycle_bin_resource_key = RecycleBinSource.SECRET
    # system=True rows (e.g. org-level MinIO credentials) are internal to
    # storage_credentials and must never be visible through this API — not
    # even their existence. `Secret.objects` and `Secret.deleted_objects` (the
    # recycle bin) already exclude them by construction (Secret.internal_rows).
    queryset = Secret.objects.all().prefetch_related(*authorship_prefetches(last_edit=False))
    serializer_class = SecretSerializer

    @extend_schema(**SECRET_USAGE_GET)
    @action(detail=True, methods=["get"], url_path="usage")
    def usage(self, request, pk=None):
        """Where this secret is referenced, for the deletion-safety dialog."""
        secret = self.get_object()
        effective = PermissionResolver().resolve(user=request.user, org_id=self.get_active_org_id())
        return Response(secret_usage_service.summary(secret=secret, effective=effective))

    @extend_schema(**SECRET_VALUE_PUT)
    @action(detail=True, methods=["put"], url_path="value")
    def value(self, request, pk=None):
        """Change this secret's value; its id and name, and so every binding, stay."""
        secret = self.get_object()
        # The new value re-keys the trigger nodes authenticating with the secret, so it
        # is a trigger-node write on every flow holding one, as editing a shared webhook
        # trigger is. After get_object (a hidden secret stays a 404), before the body.
        trigger_node_access.assert_run_on_every_flow(
            request.user, secret.org_id, TriggerNodeInspector.graphs_using_secret(secret)
        )
        serializer = SecretValueSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        secret_service.change_value(
            secret=secret,
            text=serializer.validated_data["value"],
            actor=actor_from_request(request),
        )
        return Response(self.get_serializer(secret).data)


@extend_schema(**AUDIT_FILTER_PRESET_DOMAIN)
@extend_schema_view(export_jobs=extend_schema(**AUDIT_FILTER_PRESET_EXPORT_JOBS))
class AuditFilterPresetViewSet(OrgScopedViewSetMixin, ExportJobActionMixin, viewsets.ModelViewSet):
    """
    Saved audit-search filters of the active org, each private to its author
    or shared with the org. list, retrieve, export_jobs and copy see the
    caller's own presets plus every shared one; a colleague's private preset
    404s there exactly like a preset of another org.
    Only the author can update or delete - for those actions get_queryset
    narrows to `created_by=request.user`. A copy belongs to whoever made it.
    The author may share a preset (`is_shared: true`); un-sharing is rejected
    by the serializer.

    Every request works on one audit domain, `?domain=` (default `sessions`,
    anything else but `user_actions` is a 400 before any row is read): it
    lists, creates, copies, exports and imports only that domain's presets.

    Gated entirely on the domain's own read bit - AUDIT:read for sessions,
    USER_AUDIT:read for user_actions, same as browsing each tab - presets are a
    convenience over audit data, not audit data itself, so every action
    (including create/update/destroy/copy/export/import) maps to READ rather
    than the CREATE/UPDATE/DELETE bits DEFAULT_ACTION_MAP would otherwise
    require - which were never granted for either audit resource type (see
    rbac/access/builtin_roles.json: Org Admin only has READ+EXPORT).
    """

    # Presets belong to a person, so a plugin service account never reaches them.
    permission_classes = [IsAuthenticated, DenyPluginCredential, HasOrgPermission]
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "create": Permission.READ,
        "update": Permission.READ,
        "partial_update": Permission.READ,
        "destroy": Permission.READ,
        "copy": Permission.READ,
        "export_jobs": Permission.READ,
        "import_presets": Permission.READ,
    }
    queryset = AuditFilterPreset.objects.select_related("created_by")
    serializer_class = AuditFilterPresetSerializer
    export_job_definition = export_definition(TransferJob.MainEntity.AUDIT_FILTER_PRESET)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.AUDIT_FILTER_PRESET)

    _author_only_actions = frozenset({"update", "partial_update", "destroy"})

    @property
    def domain(self) -> str:
        domain = self.request.query_params.get("domain", AuditPresetDomain.SESSIONS)
        if domain not in AuditPresetDomain.values:
            raise DRFValidationError(
                {"domain": f"Must be one of: {', '.join(AuditPresetDomain.values)}."}
            )
        return domain

    @property
    def rbac_resource_type(self) -> ResourceType:
        # Read by HasOrgPermission before anything else, so an invalid domain 400s
        # before any permission or data lookup.
        return AUDIT_PRESET_DOMAIN_RESOURCE_TYPES[self.domain]

    def get_serializer_context(self):
        return {**super().get_serializer_context(), "domain": self.domain}

    def export_job_data(self, validated_data: dict) -> dict:
        return {**validated_data, "domain": self.domain}

    def get_queryset(self):
        queryset = super().get_queryset().filter(domain=self.domain)
        if self.action in self._author_only_actions:
            return queryset.filter(created_by=self.request.user)
        return queryset.filter(Q(is_shared=True) | Q(created_by=self.request.user))

    @extend_schema(**AUDIT_FILTER_PRESET_COPY)
    @action(detail=True, methods=["post"])
    def copy(self, request, pk=None):
        preset = self.get_object()
        serializer = AuditFilterPresetCopySerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        clone = (
            AuditFilterPresetCopyService()
            .copy(
                preset,
                name=serializer.validated_data.get("name"),
                org_id=self.get_active_org_id(),
                created_by=request.user,
                is_shared=serializer.validated_data["is_shared"],
            )
            .instance
        )
        record_copy(preset, clone)
        return Response(self.get_serializer(clone).data, status=201)

    @extend_schema(**AUDIT_FILTER_PRESET_IMPORT)
    @action(detail=False, methods=["post"], url_path="import")
    def import_presets(self, request):
        file_serializer = AuditFilterPresetImportFileSerializer(data=request.data)
        file_serializer.is_valid(raise_exception=True)
        summary = self.import_export_service.import_entity(
            file_serializer.validated_data["file"],
            user=request.user,
            settings=ImportSettings(),
            org_id=self.get_active_org_id(),
            domain=self.domain,
        )
        return Response(summary, status=status.HTTP_200_OK)


class ToolFilterPresetViewSet(OrgScopedViewSetMixin, viewsets.ModelViewSet):
    """Saved tool-list filter presets, private to the author.

    Gated on TOOLS:read — presets are a convenience over tool browsing,
    so every action maps to READ.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "create": Permission.READ,
        "update": Permission.READ,
        "partial_update": Permission.READ,
        "destroy": Permission.READ,
    }
    queryset = ToolFilterPreset.objects.all()
    serializer_class = ToolFilterPresetSerializer

    def get_queryset(self):
        return super().get_queryset().filter(created_by=self.request.user)


class FlowFilterPresetViewSet(OrgScopedViewSetMixin, viewsets.ModelViewSet):
    """Saved flow-list filter presets, private to the author.

    Gated on FLOWS:read — presets are a convenience over flow browsing,
    so every action maps to READ.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "create": Permission.READ,
        "update": Permission.READ,
        "partial_update": Permission.READ,
        "destroy": Permission.READ,
    }
    queryset = FlowFilterPreset.objects.all()
    serializer_class = FlowFilterPresetSerializer

    def get_queryset(self):
        return super().get_queryset().filter(created_by=self.request.user)


class KeyValueTableViewSet(OrgScopedViewSetMixin, RecycleBinActionsMixin, viewsets.ModelViewSet):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KEY_VALUE_TABLES
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "lookup_entries": Permission.READ,
        "usage": Permission.READ,
    }
    recycle_bin_resource_key = RecycleBinSource.KEY_VALUE_TABLE
    queryset = KeyValueTable.objects.order_by(Lower("name"))
    serializer_class = KeyValueTableSerializer
    # These actions never serialize a table, so they skip counting its entries and
    # loading its authorship.
    _actions_without_table_representation = frozenset({"usage", "lookup_entries", "destroy"})

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action in self._actions_without_table_representation:
            return queryset
        return queryset.annotate(entry_count=Count("entries")).prefetch_related(
            *authorship_prefetches()
        )

    def perform_destroy(self, instance: KeyValueTable) -> None:
        KeyValueTableService().delete_table(instance, deleted_by=self.request.user)

    @extend_schema(**KEY_VALUE_TABLE_USAGE_GET)
    @action(detail=True, methods=["get"], url_path="usage")
    def usage(self, request, pk=None):
        """How many nodes and flows use this table, for the deletion confirmation dialog."""
        return Response(KeyValueTableService().usage(self.get_object()))

    @action(detail=True, methods=["post"], url_path="entries/lookup")
    @reads_only
    def lookup_entries(self, request, pk=None):
        table = self.get_object()
        serializer = KeyValueKeysSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = KeyValueTableService().lookup(table, serializer.validated_data["keys"])
        return Response({key: asdict(item) for key, item in result.items()})


class KeyValueTableEntryPagination(DefaultLimitOffsetPagination):
    """Tighter cap than the project default: every entry on a page renders a value preview."""

    max_limit = 100


class KeyValueTableEntryViewSet(
    OrgScopedChildViewSetMixin, LastEditDestroyViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KEY_VALUE_TABLES
    org_filter_path = "table__org_id"
    pagination_class = KeyValueTableEntryPagination
    queryset = KeyValueTableEntry.objects.annotate(
        updated_by_graph_id=F("updated_by_session__graph_id"),
        updated_by_graph_name=F("updated_by_session__graph__name"),
    )
    serializer_class = KeyValueTableEntrySerializer
    filter_backends = [
        DjangoFilterBackend,
        drf_filters.SearchFilter,
        KeyValueTableEntryOrderingFilter,
    ]
    search_fields = ["key"]
    ordering_fields = ["key", "updated_at", "session"]
    ordering = ["key"]

    class KeyValueTableEntryFilter(FilterSet):
        # Plain number, not ModelChoiceFilter: that validates against every org's
        # tables, so a foreign id (200, empty) would be distinguishable from a missing one (400).
        table = NumberFilter(field_name="table_id")

    filterset_class = KeyValueTableEntryFilter

    def list(self, request, *args, **kwargs):
        # Page ids first, previews second: Postgres evaluates cheap select-list
        # expressions below the Sort, so previewing the sorted query would render every
        # matching row's value to text, not just the page's.
        page_ids = self.paginate_queryset(
            self.filter_queryset(self.get_queryset()).values_list("pk", flat=True)
        )
        entries = KeyValueTableService().with_value_preview(
            self.get_queryset().filter(pk__in=page_ids)
        )
        entry_by_id = {entry.pk: entry for entry in entries}
        # An entry deleted between the two queries is skipped, not a KeyError.
        page = [entry_by_id[entry_id] for entry_id in page_ids if entry_id in entry_by_id]
        return self.get_paginated_response(self.get_serializer(page, many=True).data)

    def get_serializer_class(self):
        if self.action == "list":
            return KeyValueTableEntryListSerializer
        return KeyValueTableEntrySerializer

    def perform_update(self, serializer) -> None:
        # A hand edit is no longer "written by run N". The instance still carries the
        # queryset's annotations from before the save, so clear them for the response.
        entry = serializer.save(updated_by_session=None)
        entry.updated_by_graph_id = entry.updated_by_graph_name = None


class TwilioConfigureWebhookView(generics.GenericAPIView):
    """Set the VoiceUrl on a Twilio phone number to the configured voice stream URL.

    Credentials and the target channel are org-owned (RealtimeChannel is an
    OrgScopedModel) — org isolation is enforced in two
    layers here: `HasOrgPermission` checks that the caller's role has
    VOICE:UPDATE permission in their active org (a generic role-bit check,
    with no knowledge of this specific channel), and the manual
    `channel.org_id != active_org_id` check below verifies that the
    *specific* channel resolved by `channel_token` actually belongs to the
    caller's active org. The manual check is not a superadmin gate and must
    stay: a channel belonging to another org (or no channel at all) is
    rejected exactly like a missing token, via the same 404 "Channel not
    found" response, so existence never leaks.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.VOICE
    # Plain GenericAPIView (not router-registered), so DRF never populates
    # view.action — HasOrgPermission needs it declared explicitly. This is a
    # POST-only endpoint that mutates the Twilio webhook config of an
    # existing channel, so it maps to "update" (Permission.UPDATE) in
    # DEFAULT_ACTION_MAP, not "create" (no new resource is created).
    action = "update"

    @extend_schema(**TWILIO_CONFIGURE_WEBHOOK_POST)
    def post(self, request):
        phone_sid = request.data.get("phone_sid")
        channel_token = request.data.get("channel_token")

        try:
            webhook_url = TwilioService().configure_webhook(
                phone_sid=phone_sid,
                channel_token=channel_token,
                org_id=resolve_active_org_id(request),
            )
        except TwilioServiceError as e:
            return Response({"error": e.message}, status=e.status_code)

        return Response({"webhook_url": webhook_url})
