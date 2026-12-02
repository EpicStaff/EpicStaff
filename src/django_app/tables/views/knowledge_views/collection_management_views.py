from django.db.models import Count
from drf_spectacular.utils import (
    extend_schema,
    extend_schema_view,
)
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.gates import HasOrgPermission
from rbac.authorship import authorship_prefetches
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin
from rbac.scoping.mixins import OrgScopedViewSetMixin
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.exceptions import CollectionNotFoundException
from tables.import_export.enums import EntityType
from tables.models import TransferJob
from tables.models.knowledge_models.collection_models import SourceCollection
from tables.serializers.knowledge_serializers import (
    CopySourceCollectionSerializer,
    SourceCollectionBulkDeleteSerializer,
    SourceCollectionCreateSerializer,
    SourceCollectionDetailSerializer,
    SourceCollectionListSerializer,
    SourceCollectionUpdateSerializer,
)
from tables.serializers.serializers import InspectImportRequestSerializer
from tables.serializers.transfer_job_serializers import ExportJobCreateSerializer
from tables.services.delete_services.base_delete_service import _ItemDeleteRule
from tables.services.import_export_service import ViewSetImportExportService
from tables.services.knowledge_services.collection_management_service import (
    CollectionManagementService,
)
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.redis_service import RedisService
from tables.services.transfer_jobs.export_definitions import export_definition
from tables.swagger_schemas.knowledge_schemas.collection_management_schemas import (
    SOURCE_COLLECTION_AVAILABLE_RAGS_GET,
    SOURCE_COLLECTION_BULK_DELETE_POST,
    SOURCE_COLLECTION_COPY_POST,
    SOURCE_COLLECTION_DELETE,
    SOURCE_COLLECTION_GET,
    SOURCE_COLLECTION_PATCH,
    SOURCE_COLLECTION_POST,
    SOURCE_COLLECTION_PUT,
    SOURCE_COLLECTIONS_GET,
)
from tables.views.mixins import ExportJobActionMixin, InspectActionMixin
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from tables.views.role_access_mixin import RoleAccessActionMixin
from user_audit.recorder import record_copy

redis_service = RedisService()


@extend_schema_view(
    export_jobs=extend_schema(request=ExportJobCreateSerializer),
    inspect_import=extend_schema(request={"multipart/form-data": InspectImportRequestSerializer}),
)
class SourceCollectionViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedViewSetMixin,
    ExportJobActionMixin,
    InspectActionMixin,
    RecycleBinActionsMixin,
    RoleAccessActionMixin,
    viewsets.ModelViewSet,
):
    """
    ViewSet for SourceCollection CRUD operations.

    Endpoints:
    - GET /source-collections/ - List all collections
    - GET /source-collections/{id}/ - Retrieve a specific collection
    - POST /source-collections/ - Create a new empty collection
    - POST /source-collections/{id}/copy/ - Copy collection (shares content)
    - PATCH /source-collections/{id}/ - Update collection name
    - PUT /source-collections/{id}/ - Update collection name
    - DELETE /source-collections/{id}/ - Delete collection (cleans unreferenced content)
    - POST /source-collections/bulk-delete/ - Bulk delete source collections
    - GET /source-collections/{id}/available-rags/ - Get available RAG configurations for a collection
    - POST /source-collections/export-jobs/ - Queue an export of collections, with their files
    - POST /source-collections/import/inspect/ - Review an export file before importing it
    - GET /source-collections/recycle-bin/ - List the org's binned collections
    - POST /source-collections/{id}/restore/ - Restore a binned collection
    - DELETE /source-collections/{id}/purge/ - Delete a binned collection for good (superadmin only)
    - GET /source-collections/{id}/role-access/ - Who has access: every role, its actions and why

    Each collection is checked per item: the caller is served only the collections it may
    View, and every action on one needs that action on it.
    """

    queryset = SourceCollection.objects.all()

    http_method_names = ["get", "post", "patch", "put", "delete"]

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KNOWLEDGE_SOURCES
    entity_permission_kind = "knowledge_source"
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "bulk_delete": Permission.DELETE,
        "copy": Permission.CREATE,
        "available_rags": Permission.READ,
        "export_jobs": Permission.EXPORT,
        "inspect_import": Permission.CREATE,
        "role_access": Permission.READ,
    }
    recycle_bin_resource_key = RecycleBinSource.COLLECTION
    export_job_definition = export_definition(TransferJob.MainEntity.SOURCE_COLLECTION)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.import_export_service = ViewSetImportExportService(EntityType.SOURCE_COLLECTION)

    def get_queryset(self):
        """The active org's collections the caller may View, optimized per action."""
        queryset = super().get_queryset()

        if self.action == "list" or self.action == "retrieve":
            queryset = queryset.prefetch_related("documents", *authorship_prefetches()).annotate(
                document_count=Count("documents")
            )

        return queryset

    def get_serializer_class(self):
        """Return appropriate serializer based on action."""
        if self.action == "list":
            return SourceCollectionListSerializer
        elif self.action == "retrieve":
            return SourceCollectionDetailSerializer
        elif self.action == "create":
            return SourceCollectionCreateSerializer
        elif self.action in ["update", "partial_update"]:
            return SourceCollectionUpdateSerializer
        elif self.action == "copy":
            return CopySourceCollectionSerializer

        return SourceCollectionListSerializer

    @extend_schema(**SOURCE_COLLECTIONS_GET)
    def list(self, request, *args, **kwargs):
        queryset = self.filter_queryset(self.get_queryset())
        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(**SOURCE_COLLECTION_GET)
    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @extend_schema(**SOURCE_COLLECTION_POST)
    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        collection = CollectionManagementService.create_collection(
            collection_name=serializer.validated_data.get("collection_name"),
            description=serializer.validated_data.get("description", ""),
            created_by=request.user,
            collection_origin=serializer.validated_data.get("collection_origin"),
            org_id=self.get_active_org_id(),
        )

        output_serializer = SourceCollectionDetailSerializer(
            collection, context=self.get_serializer_context()
        )
        return Response(output_serializer.data, status=status.HTTP_201_CREATED)

    @extend_schema(**SOURCE_COLLECTION_PUT)
    def update(self, request, *args, **kwargs):
        return self.partial_update(request, *args, **kwargs)

    @extend_schema(**SOURCE_COLLECTION_PATCH)
    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        try:
            updated_collection = CollectionManagementService.update_collection(
                collection_id=instance.collection_id,
                collection_name=serializer.validated_data.get("collection_name"),
                description=serializer.validated_data.get("description"),
                user=request.user,
            )

            output_serializer = SourceCollectionDetailSerializer(
                updated_collection, context=self.get_serializer_context()
            )
            return Response(output_serializer.data)

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(**SOURCE_COLLECTION_DELETE)
    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()

        try:
            result = CollectionManagementService.delete_collection(
                collection_id=instance.collection_id, deleted_by=request.user
            )

            return Response(
                {"message": "Collection deleted successfully", **result},
                status=status.HTTP_200_OK,
            )

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(**SOURCE_COLLECTION_BULK_DELETE_POST)
    @action(detail=False, methods=["post"], url_path="bulk-delete")
    def bulk_delete(self, request):
        body = SourceCollectionBulkDeleteSerializer(data=request.data)
        if not body.is_valid():
            return Response({"error": body.error_message}, status=status.HTTP_400_BAD_REQUEST)

        # Ids of another org, and of collections the caller cannot View, are silently
        # ignored (no existence leak); every collection found needs Delete, all or nothing.
        delete_rule = _ItemDeleteRule(
            self.get_entity_permission_resolver(), kind_for(self.entity_permission_kind)
        )
        owned = SourceCollection.objects.filter(
            org_id=self.get_active_org_id(),
            collection_id__in=body.validated_data["collection_ids"],
        )
        collections = list(delete_rule.viewable(owned).only("pk"))
        delete_rule.assert_may_delete(collections)
        collection_ids = [collection.pk for collection in collections]

        result = CollectionManagementService.bulk_delete_collections(
            collection_ids, deleted_by=request.user
        )

        return Response(
            {
                "message": f"Successfully deleted {result['deleted_count']} collection(s)",
                **result,
            },
            status=status.HTTP_200_OK,
        )

    @extend_schema(**SOURCE_COLLECTION_COPY_POST)
    @action(detail=True, methods=["post"])
    def copy(self, request, pk=None):
        # get_object() is org-scoped (404 for another org's collection, or one the caller
        # cannot view). A copy needs Export on its source besides Create on the type.
        collection = self.get_object()
        self.assert_entity_action([collection.pk], Permission.EXPORT)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            new_collection = CollectionManagementService.copy_collection(
                source_collection_id=collection.collection_id,
                new_collection_name=serializer.validated_data.get("new_collection_name"),
                org_id=self.get_active_org_id(),
                user=request.user,
            )
            record_copy(collection, new_collection)

            output_serializer = SourceCollectionDetailSerializer(
                new_collection, context=self.get_serializer_context()
            )

            return Response(
                {
                    "message": "Collection copied successfully",
                    "collection": output_serializer.data,
                },
                status=status.HTTP_201_CREATED,
            )

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(**SOURCE_COLLECTION_AVAILABLE_RAGS_GET)
    @action(detail=True, methods=["get"], url_path="available-rags")
    def available_rags(self, request, pk=None):
        # get_object() is org-scoped (404 for another org's collection).
        collection = self.get_object()
        try:
            # Get all RAG configurations for this collection
            rag_configs = CollectionManagementService.get_rag_configurations(
                collection.collection_id
            )

            # Get status filter from query params (default to completed,new)
            status_filter = request.query_params.get("status", "completed,new")
            allowed_statuses = [s.strip() for s in status_filter.split(",") if s.strip()]

            # Filter by status
            filtered_configs = [
                config for config in rag_configs if config.get("status") in allowed_statuses
            ]

            response_data = []
            for config in filtered_configs:
                response_data.append(
                    {
                        "rag_id": config.get("rag_id"),
                        "rag_type": config.get("rag_type"),
                        "rag_status": config.get("status"),
                        "collection_id": int(pk),
                        "created_at": config.get("created_at"),
                        "updated_at": config.get("updated_at"),
                    }
                )

            return Response(response_data, status=status.HTTP_200_OK)

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
