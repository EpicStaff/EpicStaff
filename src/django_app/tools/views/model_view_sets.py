from agents.services.tool_connection_impact_service import ToolConnectionImpactService
from django.db import transaction
from django.db.models import NOT_PROVIDED, Exists, OuterRef, Q, Value
from django_filters.rest_framework import (
    DjangoFilterBackend,
)
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.gates import (
    DenyPluginCredential,
    HasOrgPermission,
    IsPerson,
)
from rbac.access.resolver import PermissionResolver
from rbac.authorship import (
    authorship_prefetches,
    resolve_author,
)
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import (
    OrgScopedHybridViewSetMixin,
    OrgScopedViewSetMixin,
)
from rest_framework import (
    status,
    viewsets,
)
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.exceptions import (
    BuiltInToolCopyRequiresVenvCreateError,
    BuiltInToolModificationError,
    ToolUpdateBreaksConnectionsError,
)
from tables.import_export.enums import EntityType
from tables.import_export.services.import_service import ImportSettings
from tables.models import (
    TransferJob,
)
from tables.models.python_models import linked_secrets_prefetch
from tables.serializers.serializers import (
    BulkIdsSerializer,
    ImportRequestSerializer,
)
from tables.serializers.transfer_job_serializers import (
    ExportJobCreateSerializer,
)
from tables.services.import_export_service import (
    ViewSetImportExportService,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.secrets.secret_code_inspector import (
    secret_code_access,
)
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
from tables.views.mixins import (
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
)
from tables.views.recycle_bin_mixins import (
    RECYCLE_BIN_ACTION_MAP,
    RecycleBinActionsMixin,
)
from tables.views.secret_use import (
    SecretUseCheckedViewSetMixin,
)
from user_audit.context import mark_request_handled
from user_audit.read_only import reads_only

from tools.filters import McpToolFilter, PythonCodeToolFilter
from tools.models import (
    McpTool,
    McpToolFavorite,
    PythonCodeTool,
    PythonCodeToolConfig,
    PythonCodeToolFavorite,
    ToolFilterPreset,
)
from tools.serializers import (
    McpToolSerializer,
    PythonCodeToolConfigSerializer,
    PythonCodeToolSerializer,
    ToolFilterPresetSerializer,
)
from tools.services.copy_services import McpToolCopyService, PythonCodeToolCopyService


@extend_schema_view(
    copy=extend_schema(**PYTHON_CODE_TOOL_COPY_POST),
    list=extend_schema(parameters=[TOOL_ORDERING_PARAMETER]),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class PythonCodeToolViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedHybridViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    """
    A viewset for viewing and editing PythonCodeTool instances.
    Built-in tools are global; custom tools are org-owned.
    Prevents modifications or deletions of built-in tools.
    """

    # No StorageGrantCheckedViewSetMixin, by design: a tool has no grant boxes to check;
    # its storage follows the files its surface grants. This is an accepted risk. See
    # `_visit_tools` in storage_credentials/services/storage_demand_collector.py.
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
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
    filterset_class = PythonCodeToolFilter

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.PYTHON_CODE_TOOL)

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the tool, unless new variables break connections the caller didn't confirm.

        Only the active org's connections are checked and listed: a connection in
        another org is never named to the caller. A built-in tool never gets here with
        new variables, because `PythonCodeToolSerializer.validate` refuses that first.

        Raises:
            ToolUpdateBreaksConnectionsError: The new variables make a setting required
                that some allowed connections in the active org don't set, and the
                request lacks `?confirm_broken_connections=true`.
        """
        confirmed = self.request.query_params.get("confirm_broken_connections", "").lower()
        if "variables" in serializer.validated_data and confirmed != "true":
            broken = ToolConnectionImpactService.find_broken_connections(
                serializer.instance,
                serializer.validated_data["variables"],
                org_id=self.get_active_org_id(),
            )
            if broken:
                raise ToolUpdateBreaksConnectionsError(broken)
        super().perform_update(serializer)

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

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        if instance.built_in:
            raise BuiltInToolModificationError()
        return super().destroy(request, *args, **kwargs)

    def check_copy_allowed(self, request, instance) -> None:
        # The copy is the caller's own code, which reads the secrets it declares.
        declared = instance.python_code.linked_secrets()
        if declared:
            secret_code_access.assert_user_may_recreate(
                request.user, self.get_active_org_id(), declared
            )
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
        body = BulkIdsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        ids = body.validated_data["ids"]
        # Each binned tool records itself; a request that binned none records nothing.
        mark_request_handled()

        with transaction.atomic():
            # Built-in tools are silently excluded, never rejected — they are
            # simply not part of the deletable queryset (org_id also filters
            # them out since built-ins have org_id=None, but built_in=False
            # is kept explicit for clarity/defense-in-depth).
            tool_list = PythonCodeTool.objects.filter(
                id__in=ids,
                org_id=self.get_active_org_id(),
                built_in=False,
            )
            deleted_count = tool_list.count()
            for tool in tool_list:
                move_to_recycle_bin(tool, request.user)

        return Response({"deleted": deleted_count, "ids": ids}, status=status.HTTP_200_OK)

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


class PythonCodeToolConfigViewSet(
    SecretUseCheckedViewSetMixin, OrgScopedViewSetMixin, viewsets.ModelViewSet
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    rbac_action_map = {**DEFAULT_ACTION_MAP}
    queryset = PythonCodeToolConfig.objects.select_related("tool").prefetch_related(
        *authorship_prefetches(last_edit=False)
    )
    serializer_class = PythonCodeToolConfigSerializer
    secret_use_check = check_python_code_tool_config_write
    filter_backends = [DjangoFilterBackend]
    filterset_fields = ["tool", "name"]


@extend_schema_view(
    copy=extend_schema(**MCP_TOOL_COPY_POST),
    list=extend_schema(parameters=[TOOL_ORDERING_PARAMETER]),
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
)
class McpToolViewSet(
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    CopyActionMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    ToolUsageActionsMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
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
    }
    export_job_definition = export_definition(TransferJob.MainEntity.MCP_TOOL)
    # Copy stays ungated on purpose: the copy keeps the source's auth secret and
    # transport, and any later edit of the copy goes through the secret Use check.
    copy_service_class = McpToolCopyService
    copy_serializer_class = McpToolSerializer
    secret_use_check = check_mcp_tool_write

    queryset = McpTool.objects.select_related("auth_secret").prefetch_related(
        *authorship_prefetches()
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
        body = BulkIdsSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        ids = body.validated_data["ids"]
        # Each binned tool records itself; a request that binned none records nothing.
        mark_request_handled()

        with transaction.atomic():
            # McpTool has no built-in concept — every matching id is deletable.
            tool_list = McpTool.objects.filter(id__in=ids, org_id=self.get_active_org_id())
            deleted_count = tool_list.count()
            for tool in tool_list:
                move_to_recycle_bin(tool, request.user)

        return Response({"deleted": deleted_count, "ids": ids}, status=status.HTTP_200_OK)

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


class ToolFilterPresetViewSet(OrgScopedViewSetMixin, viewsets.ModelViewSet):
    """Saved tool-list filter presets, private to the author.

    Gated on TOOLS:read — presets are a convenience over tool browsing,
    so every action maps to READ. A person's own: refused to a plugin's service
    account, which is not a user and so can author none.
    """

    # Presets belong to a person: a plugin service account or the system key never reaches them.
    permission_classes = [IsAuthenticated, DenyPluginCredential, IsPerson, HasOrgPermission]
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
