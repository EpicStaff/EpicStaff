from agents.services.tool_connection_impact_service import ToolConnectionImpactService
from django.db import transaction
from django.db.models import NOT_PROVIDED, Prefetch, Q
from django_filters import rest_framework as filters
from django_filters.rest_framework import (
    DjangoFilterBackend,
)
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from rbac.access.action_map import CONTENT_FOLLOWS_ROOT_ACTION_MAP, DEFAULT_ACTION_MAP
from rbac.access.gates import (
    HasOrgPermission,
)
from rbac.access.resolver import PermissionResolver
from rbac.authorship import (
    authorship_prefetches,
)
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin
from rbac.scoping.mixins import (
    OrgScopedHybridViewSetMixin,
    OrgScopedViewSetMixin,
)
from rest_framework import (
    viewsets,
)
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.exceptions import (
    BuiltInToolCopyRequiresVenvCreateError,
    ToolUpdateBreaksConnectionsError,
)
from tables.filters import _item_id_filter
from tables.import_export.enums import EntityType
from tables.models import (
    TransferJob,
)
from tables.models.label_models import Label
from tables.models.python_models import linked_secrets_prefetch
from tables.serializers.transfer_job_serializers import (
    ExportJobCreateSerializer,
)
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.import_export_service import (
    ViewSetImportExportService,
)
from tables.services.machine_file_access.ceiling import MachineFileAccessCeiling
from tables.services.machine_file_access.node_run_input_lock import NodeRunInputLock
from tables.services.machine_file_access.tool_lock import PythonToolCodeLock
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.secrets.secret_use_checks import (
    check_mcp_tool_write,
    check_python_code_tool_config_write,
    check_python_code_tool_write,
)
from tables.services.tools_usage_service import (
    get_mcp_tool_usage_detail,
    get_python_code_tool_usage_detail,
)
from tables.services.transfer_jobs.export_definitions import export_definition
from tables.swagger_schemas.tools_schemas import (
    MCP_TOOL_BULK_DELETE_POST,
    MCP_TOOL_COPY_POST,
    MCP_TOOL_IMPORT_POST,
    PYTHON_CODE_TOOL_BULK_DELETE_POST,
    PYTHON_CODE_TOOL_COPY_POST,
    PYTHON_CODE_TOOL_IMPORT_POST,
)
from tables.swagger_schemas.tools_usage_schemas import (
    MCP_TOOL_USAGE_DETAIL_GET,
    MCP_TOOL_USAGE_POST,
    PYTHON_CODE_TOOL_USAGE_DETAIL_GET,
    PYTHON_CODE_TOOL_USAGE_POST,
)
from tables.views.mixins import (
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    _ItemBulkDeleteToRecycleBinMixin,
)
from tables.views.recycle_bin_mixins import (
    RECYCLE_BIN_ACTION_MAP,
    RecycleBinActionsMixin,
)
from tables.views.secret_use import (
    SecretUseCheckedViewSetMixin,
)
from user_audit.read_only import reads_only

from tools.models import (
    McpTool,
    PythonCodeTool,
    PythonCodeToolConfig,
)
from tools.serializers import (
    McpToolSerializer,
    PythonCodeToolConfigSerializer,
    PythonCodeToolSerializer,
)
from tools.serializers.python_code_tool_serializers import _CODE_EDIT_LOCK_CONTEXT_KEY
from tools.services.copy_services import McpToolCopyService, PythonCodeToolCopyService
from tools.views.mixins import ToolImportActionMixin


class _PythonCodeToolFilter(filters.FilterSet):
    python_code = _item_id_filter("python_code_id")

    class Meta:
        model = PythonCodeTool
        fields = ["name", "python_code"]


class _PythonCodeToolConfigFilter(filters.FilterSet):
    tool = _item_id_filter("tool_id")

    class Meta:
        model = PythonCodeToolConfig
        fields = ["tool", "name"]


@extend_schema_view(
    copy=extend_schema(**PYTHON_CODE_TOOL_COPY_POST),
    import_entity=extend_schema(**PYTHON_CODE_TOOL_IMPORT_POST),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class PythonCodeToolViewSet(
    SecretUseCheckedViewSetMixin,
    EntityPermissionQuerysetMixin,
    OrgScopedHybridViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolImportActionMixin,
    ToolUsageActionsMixin,
    _ItemBulkDeleteToRecycleBinMixin,
    RecycleBinActionsMixin,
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
        "export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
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
        .prefetch_related(linked_secrets_prefetch("python_code"), *authorship_prefetches())
    )
    serializer_class = PythonCodeToolSerializer
    secret_use_check = check_python_code_tool_write
    filter_backends = [DjangoFilterBackend]
    filterset_class = _PythonCodeToolFilter

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.PYTHON_CODE_TOOL)

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the tool, unless the caller may not change what it runs or new variables
        break connections the caller didn't confirm.

        Only the active org's connections are checked and listed: a connection in
        another org is never named to the caller. A built-in tool never gets here with
        new variables, because `PythonCodeToolSerializer.validate` refuses that first.

        Raises:
            MachineFileAccessDeniedError: The save changes what the tool runs with files
                and the caller lacks a file action of a machine it is allowed in.
            ToolUpdateBreaksConnectionsError: The new variables make a setting required
                that some allowed connections in the active org don't set, and the
                request lacks `?confirm_broken_connections=true`.
        """
        # The checks below and the secret Use check must judge the tool as this save
        # finds it: an instance read before another save of it committed would let this
        # save pass on, or write back, what that save changed.
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=PythonCodeTool.all_objects.select_for_update(of=("self",))
        )
        self._code_lock().assert_may_change_tool_code(
            serializer.instance, serializer.validated_data
        )
        confirmed = self.request.query_params.get("confirm_broken_connections", "").lower()
        if "variables" in serializer.validated_data and confirmed != "true":
            broken, has_hidden_broken_connections = (
                ToolConnectionImpactService.find_broken_connections(
                    serializer.instance,
                    serializer.validated_data["variables"],
                    org_id=self.get_active_org_id(),
                    _resolver=self.get_entity_permission_resolver(),
                )
            )
            if broken or has_hidden_broken_connections:
                raise ToolUpdateBreaksConnectionsError(broken, has_hidden_broken_connections)
        super().perform_update(serializer)

    def get_serializer_context(self):
        context = super().get_serializer_context()
        # Only a response about one tool tells why its code, name, description or variables
        # are locked: a list would read the reach of every tool on the page.
        if self.action in ("retrieve", "update", "partial_update"):
            context[_CODE_EDIT_LOCK_CONTEXT_KEY] = self._code_lock()
        return context

    def _code_lock(self) -> PythonToolCodeLock:
        return PythonToolCodeLock(MachineFileAccessCeiling(self.get_entity_permission_resolver()))

    def get_queryset(self):
        # Only this org's labels and the built-in ones: a built-in tool carries every
        # org's labels on the same relation. The serializer splits them in Python.
        labels = Label.objects.filter(Q(org_id=self.get_active_org_id()) | Q(org__isnull=True))
        return (
            super()
            .get_queryset()
            .prefetch_related(Prefetch("labels", queryset=labels))
            .order_by("-id")
        )

    def check_copy_allowed(self, request, instance) -> None:
        # A copy of a built-in tool with libraries gets a venv with them in this org.
        if instance.built_in and instance.libraries:
            effective_permissions = PermissionResolver().resolve(
                user=request.user, org_id=self.get_active_org_id()
            )
            if not effective_permissions.can(ResourceType.VENVS, Permission.CREATE):
                raise BuiltInToolCopyRequiresVenvCreateError()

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


@extend_schema_view(
    copy=extend_schema(**MCP_TOOL_COPY_POST),
    import_entity=extend_schema(**MCP_TOOL_IMPORT_POST),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class McpToolViewSet(
    SecretUseCheckedViewSetMixin,
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolImportActionMixin,
    ToolUsageActionsMixin,
    _ItemBulkDeleteToRecycleBinMixin,
    RecycleBinActionsMixin,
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
        "export_jobs": Permission.EXPORT,
        "import_entity": Permission.CREATE,
        "inspect_import": Permission.CREATE,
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
    filterset_fields = ["name", "tool_name"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.MCP_TOOL)

    def get_queryset(self):
        return super().get_queryset().order_by("-id")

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

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the tool, unless the save changes how it is reached or called and the caller may not.

        Raises:
            MachineFileAccessDeniedError: The save changes a field the run takes and the
                caller lacks a file action of an agent or task node that allows the tool.
        """
        # The lock judges the tool as this save finds it.
        lock_org_checked_saves(serializer.instance.org_id)
        serializer.instance.refresh_from_db(
            from_queryset=McpTool.all_objects.select_for_update(no_key=True, of=("self",))
        )
        NodeRunInputLock(
            MachineFileAccessCeiling(self.get_entity_permission_resolver())
        ).assert_may_change_mcp_tool(serializer.instance, serializer.validated_data)
        super().perform_update(serializer)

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
