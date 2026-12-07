from collections.abc import Iterable

from drf_spectacular.utils import extend_schema
from rbac.access.action_map import CONTENT_FOLLOWS_ROOT_ACTION_MAP, DEFAULT_ACTION_MAP
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import HasOrgPermission
from rbac.models.api_key import ApiKey
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import EntityPermissionQuerysetMixin
from rbac.scoping.mixins import (
    OrgScopedChildViewSetMixin,
    OrgScopedServiceViewSetMixin,
)
from rest_framework import mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.exceptions import (
    CollectionNotFoundException,
    DocumentNotFoundException,
    DocumentsNotFoundException,
    DocumentUploadException,
    FileSizeExceededException,
    InvalidFieldType,
    InvalidFileTypeException,
    NoFilesProvidedException,
)
from tables.models import DocumentMetadata, SourceCollection
from tables.serializers.knowledge_serializers import (
    CopyDocumentsSerializer,
    DocumentBulkDeleteSerializer,
    DocumentContentUpdateSerializer,
    DocumentDetailSerializer,
    DocumentListSerializer,
    DocumentMetadataSerializer,
    DocumentUploadSerializer,
    ImportFromStorageSerializer,
)
from tables.services.delete_services.base_delete_service import _ItemDeleteRule
from tables.services.knowledge_services.document_management_service import (
    DocumentManagementService,
)
from tables.services.knowledge_services.storage_document_import_service import (
    StorageDocumentImportService,
)
from tables.services.storage_service import get_storage_manager
from tables.swagger_schemas.knowledge_schemas.document_management_schemas import (
    COLLECTION_DOCUMENTS_LIST_GET,
    DOCUMENTS_BULK_DELETE_POST,
    DOCUMENTS_CONTENT_GET,
    DOCUMENTS_CONTENT_PUT,
    DOCUMENTS_COPY_POST,
    DOCUMENTS_DESTROY_DELETE,
    DOCUMENTS_DOWNLOAD_GET,
    DOCUMENTS_IMPORT_FROM_STORAGE_POST,
    DOCUMENTS_LIST_GET,
    DOCUMENTS_PREVIEW_GET,
    DOCUMENTS_RETRIEVE_GET,
    DOCUMENTS_UPLOAD_POST,
)
from tables.utils.document_serving import (
    build_archive_response,
    build_file_response,
    build_preview_response,
)

_DOCUMENT_ORG_PATH = "source_collection__org_id"
_KNOWLEDGE_SOURCE = "knowledge_source"


class _DocumentsByCollection:
    """Documents asked for by id, each checked through the collection it belongs to.

    A document whose collection the caller may not View is out of reach, exactly like
    a missing document or one of another organization: the resolver answers only for
    the collections of its organization.
    """

    def __init__(self, entity_permissions: EntityPermissionResolver):
        self._entity_permissions = entity_permissions
        self._kind = kind_for(_KNOWLEDGE_SOURCE)
        # Reach is the bulk delete's: a document is in reach when its collection is viewable.
        self._reach = _ItemDeleteRule(entity_permissions, self._kind, root_path="source_collection")

    def collections_of_viewable(self, document_ids: Iterable[int]) -> dict[int, int]:
        """Return the collection id of each requested document in reach, by document id."""
        return dict(
            self._reach.viewable(
                DocumentMetadata.objects.filter(document_id__in=document_ids)
            ).values_list("document_id", "source_collection_id")
        )

    def assert_reachable(self, document_ids: list[int], action: Permission) -> None:
        """Require every document in reach and `action` on each of their collections.

        Raises:
            DocumentsNotFoundException: Names every document out of reach, in request order.
            EntityPermissionDeniedError: All are in reach and some collection lacks `action`.
        """
        collections = self.collections_of_viewable(document_ids)
        out_of_reach = [
            document_id for document_id in document_ids if document_id not in collections
        ]
        if out_of_reach:
            raise DocumentsNotFoundException(out_of_reach)
        self.assert_can_on_collections(collections.values(), action)

    def assert_can_on_collections(
        self,
        collection_ids: Iterable[int],
        action: Permission,
        *,
        not_found: Exception | None = None,
    ) -> None:
        """Require `action` on every collection, all or nothing (`EntityPermissionResolver.assert_can`).

        Args:
            not_found: Raised for a collection out of reach; a bare 404 by default.
        """
        self._entity_permissions.assert_can(
            self._kind, collection_ids, action, not_found=not_found or NotFound()
        )


def _audit_actor(request) -> str:
    """Name the caller for an audit log line.

    A SYSTEM API key authenticates as SystemServicePrincipal, which has no user
    id, so the key itself is the attributable actor.
    """
    api_key = request.auth if isinstance(request.auth, ApiKey) else None
    if api_key is None:
        return f"user:{request.user.pk}"
    if api_key.key_type == ApiKey.KeyType.SYSTEM:
        return f"system api_key:{api_key.pk}"
    return f"user:{request.user.pk} via api_key:{api_key.pk}"


class DocumentManagementViewSet(OrgScopedServiceViewSetMixin, viewsets.GenericViewSet):
    """
    ViewSet for document upload operations within a collection.

    Endpoints:
    - POST /source-collections/{collection_id}/documents/upload/ - Upload files
    - POST /documents/source-collection/{collection_id}/from-storage/ - Import storage files
    - POST /documents/bulk-delete/ - Delete multiple documents
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KNOWLEDGE_SOURCES
    # Adding documents to a collection, or removing them, edits the collection.
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        "upload_documents": Permission.UPDATE,
        "import_from_storage": Permission.UPDATE,
        "bulk_delete": Permission.UPDATE,
    }

    def get_serializer_class(self):
        if self.action == "upload_documents":
            return DocumentUploadSerializer
        elif self.action == "import_from_storage":
            return ImportFromStorageSerializer
        elif self.action == "bulk_delete":
            return DocumentBulkDeleteSerializer
        return DocumentMetadataSerializer

    @extend_schema(**DOCUMENTS_UPLOAD_POST)
    @action(
        detail=False,
        methods=["post"],
        url_path="source-collections/(?P<collection_id>[^/.]+)/upload",
        parser_classes=[MultiPartParser, FormParser],
    )
    def upload_documents(self, request, collection_id=None):
        try:
            collection_id = int(collection_id)
        except (ValueError, TypeError) as e:
            raise InvalidFieldType("collection_id", collection_id) from e

        # The collection must live in the active org and be editable by the caller.
        self.get_in_active_org_or_404(
            SourceCollection, collection_id, entity_action=Permission.UPDATE
        )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        files = serializer.validated_data["files"]

        try:
            # Use service to handle all business logic
            created_documents = DocumentManagementService.upload_files_batch(
                collection_id=collection_id, uploaded_files=files, user=request.user
            )

            # Serialize response
            response_serializer = DocumentMetadataSerializer(created_documents, many=True)

            return Response(
                {
                    "message": f"Successfully uploaded {len(created_documents)} file(s)",
                    "documents": response_serializer.data,
                },
                status=status.HTTP_201_CREATED,
            )

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except NoFilesProvidedException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except (FileSizeExceededException, InvalidFileTypeException) as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except DocumentUploadException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    # NOTE: this ViewSet is not router-registered; the only URL is the explicit
    # path() in tables/urls.py. url_path mirrors that route for readability.
    @extend_schema(**DOCUMENTS_IMPORT_FROM_STORAGE_POST)
    @action(
        detail=False,
        methods=["post"],
        url_path="source-collection/(?P<collection_id>[^/.]+)/from-storage",
    )
    def import_from_storage(self, request, collection_id=None):
        try:
            collection_id = int(collection_id)
        except (ValueError, TypeError) as e:
            raise InvalidFieldType("collection_id", collection_id) from e

        org_id = self.get_active_org_id()
        self.get_in_active_org_or_404(
            SourceCollection, collection_id, entity_action=Permission.UPDATE
        )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # Every other error propagates to the exception handler:
        # StorageFilesNotFoundException as the same generic 404 as the
        # collection, EntityPermissionDeniedError for a file without Export,
        # the DocumentUploadException family (nothing importable, a limit
        # exceeded, files rejected by validation) as a 400.
        import_service = StorageDocumentImportService(
            get_storage_manager(), entity_permissions=EntityPermissionResolver.for_request(request)
        )
        try:
            result = import_service.import_files(
                actor=_audit_actor(request),
                user=request.user,
                org_id=org_id,
                collection_id=collection_id,
                storage_file_ids=serializer.validated_data["storage_file_ids"],
            )
        except CollectionNotFoundException as e:
            # Deleted after the org check above: the same generic 404 as that
            # check, without the collection id this exception's message names.
            raise NotFound() from e

        message = f"Successfully imported {len(result.documents)} file(s)"
        if result.skipped:
            message += f", skipped {len(result.skipped)}"

        return Response(
            {
                "message": message,
                "documents": DocumentMetadataSerializer(result.documents, many=True).data,
                "skipped": [skipped.to_dict() for skipped in result.skipped],
            },
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(**DOCUMENTS_BULK_DELETE_POST)
    @action(
        detail=False,
        methods=["post"],
        url_path="bulk-delete",
    )
    def bulk_delete(self, request):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        # A document follows its collection: ids out of reach (missing, of another org, or
        # of a collection the caller cannot View) are ignored, and every collection touched
        # needs Edit, all or nothing.
        delete_rule = _ItemDeleteRule(
            EntityPermissionResolver.for_request(request),
            kind_for(_KNOWLEDGE_SOURCE),
            root_path="source_collection",
        )
        documents = list(
            delete_rule.viewable(
                DocumentMetadata.objects.filter(
                    document_id__in=serializer.validated_data["document_ids"]
                )
            ).only("document_id", "source_collection_id")
        )
        delete_rule.assert_may_delete(documents)
        document_ids = [document.document_id for document in documents]

        try:
            # Use service to handle deletion
            result = DocumentManagementService.delete_documents_batch(
                document_ids, user=request.user
            )

            return Response(
                {
                    "message": f"Successfully deleted {result['deleted_count']} document(s)",
                    "deleted_documents": result["documents"],
                },
                status=status.HTTP_200_OK,
            )

        except DocumentNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except DocumentUploadException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)


class DocumentViewSet(
    EntityPermissionQuerysetMixin,
    OrgScopedChildViewSetMixin,
    mixins.RetrieveModelMixin,
    mixins.DestroyModelMixin,
    mixins.ListModelMixin,
    viewsets.GenericViewSet,
):
    """
    ViewSet for document CRUD operations.

    Endpoints:
    - GET /documents/ - List all documents
    - GET /documents/{id}/ - Retrieve single document
    - DELETE /documents/{id}/ - Delete single document
    - GET /source-collections/{collection_id}/documents/ - List collection documents

    A document follows its collection: reading needs View on it, removing one Edit,
    downloading Export. Copying needs View on every source collection and Edit on
    the target.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KNOWLEDGE_SOURCES
    entity_permission_kind = _KNOWLEDGE_SOURCE
    entity_permission_root_path = "source_collection"
    org_filter_path = _DOCUMENT_ORG_PATH
    queryset = DocumentMetadata.objects.select_related("source_collection")
    # Not about flows only: any write to a row that belongs to an item needs Edit on it.
    rbac_action_map = {
        **CONTENT_FOLLOWS_ROOT_ACTION_MAP,
        "preview": Permission.READ,
        "download": Permission.EXPORT,
        "copy": Permission.UPDATE,
        "content": Permission.READ,
        "update_content": Permission.UPDATE,
    }

    def get_serializer_class(self):
        if self.action == "list":
            return DocumentListSerializer
        elif self.action == "retrieve":
            return DocumentDetailSerializer
        elif self.action == "copy":
            return CopyDocumentsSerializer
        elif self.action == "update_content":
            return DocumentContentUpdateSerializer
        return DocumentMetadataSerializer

    @extend_schema(**DOCUMENTS_LIST_GET)
    def list(self, request, *args, **kwargs):
        # get_queryset() is org-scoped via OrgScopedChildViewSetMixin.
        queryset = self.get_queryset()
        collection_id = request.query_params.get("collection_id")
        if collection_id:
            queryset = queryset.filter(source_collection_id=collection_id)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data)

    @extend_schema(**DOCUMENTS_RETRIEVE_GET)
    def retrieve(self, request, *args, **kwargs):
        """
        Retrieve a single document by ID.
        """
        instance = self.get_object()
        serializer = self.get_serializer(instance)
        return Response(serializer.data)

    @extend_schema(**DOCUMENTS_PREVIEW_GET)
    @action(detail=True, methods=["get"], url_path="preview")
    def preview(self, request, *args, **kwargs):
        """Raw document content with ``Content-Disposition: inline`` so browsers
        render supported formats (pdf, txt, md, json, html, csv) in place. DOCX
        has no inline preview and is downloaded instead."""
        document = self.get_object()
        return build_preview_response(document)

    @extend_schema(**DOCUMENTS_CONTENT_GET)
    @action(
        detail=True,
        methods=["get"],
        url_path="content",
        parser_classes=[MultiPartParser, FormParser],
    )
    def content(self, request, *args, **kwargs):
        """Get a text document's text for editing; reading it needs only READ, like the preview."""
        document = self.get_object()
        document, text = DocumentManagementService.get_document_text(
            document.document_id, org_id=self.get_active_org_id()
        )
        detail = DocumentDetailSerializer(document, context=self.get_serializer_context())
        return Response({**detail.data, "text": text})

    @extend_schema(**DOCUMENTS_CONTENT_PUT)
    @content.mapping.put
    def update_content(self, request, *args, **kwargs):
        """Replace a text document's content and outdate the RAGs that indexed it."""
        document = self.get_object()
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = DocumentManagementService.update_document_content(
            document.document_id,
            org_id=self.get_active_org_id(),
            data=serializer.validated_data["file"].read(),
            scope=serializer.validated_data["scope"],
            expected_hash=serializer.validated_data["content_hash"],
            user=request.user,
            entity_permissions=self.get_entity_permission_resolver(),
        )
        return Response(
            DocumentDetailSerializer(updated, context=self.get_serializer_context()).data
        )

    @extend_schema(**DOCUMENTS_DESTROY_DELETE)
    def destroy(self, request, *args, **kwargs):
        """
        Delete a single document.
        """
        instance = self.get_object()
        document_id = instance.document_id

        try:
            # Use service for deletion
            result = DocumentManagementService.delete_document(document_id, user=request.user)

            return Response(
                {
                    "message": "Document deleted successfully",
                    "document_id": result["document_id"],
                    "file_name": result["file_name"],
                },
                status=status.HTTP_200_OK,
            )

        except DocumentNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(**DOCUMENTS_DOWNLOAD_GET)
    @action(detail=False, methods=["get"], url_path="download")
    def download(self, request):
        """
        Download one or multiple documents.
        A single document is returned as-is; multiple are bundled into a zip.
        """
        document_ids = self._parse_document_ids(request.query_params.get("document_ids", ""))
        if not document_ids:
            raise ValidationError("document_ids query parameter is required")

        org_id = self.get_active_org_id()
        try:
            _DocumentsByCollection(self.get_entity_permission_resolver()).assert_reachable(
                document_ids, Permission.EXPORT
            )
            documents = DocumentManagementService.get_documents_with_content(
                document_ids, org_id=org_id
            )
        except DocumentsNotFoundException as e:
            raise NotFound(str(e)) from e

        if len(documents) == 1:
            return build_file_response(documents[0])
        return build_archive_response(documents)

    @extend_schema(**DOCUMENTS_COPY_POST)
    @action(detail=False, methods=["post"], url_path="copy")
    def copy(self, request):
        """
        Copy documents into a target collection (shares binary content).
        """
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        collection_id = serializer.validated_data["collection_id"]
        document_ids = serializer.validated_data["document_ids"]
        org_id = self.get_active_org_id()
        documents = _DocumentsByCollection(self.get_entity_permission_resolver())

        try:
            # In the service's order: the target collection first, then the documents.
            documents.assert_can_on_collections(
                [collection_id],
                Permission.UPDATE,
                not_found=CollectionNotFoundException(collection_id),
            )
            documents.assert_reachable(document_ids, Permission.READ)
            copied_documents, skipped_documents = (
                DocumentManagementService.copy_documents_to_collection(
                    collection_id=collection_id,
                    document_ids=document_ids,
                    org_id=org_id,
                    user=request.user,
                )
            )

            message = f"Successfully copied {len(copied_documents)} document(s)"
            if skipped_documents:
                message += (
                    f", skipped {len(skipped_documents)} already present in the target collection"
                )

            return Response(
                {
                    "message": message,
                    "documents": DocumentMetadataSerializer(copied_documents, many=True).data,
                    "skipped": DocumentMetadataSerializer(skipped_documents, many=True).data,
                },
                status=status.HTTP_201_CREATED,
            )

        except (CollectionNotFoundException, DocumentsNotFoundException) as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @staticmethod
    def _parse_document_ids(raw_value: str) -> list:
        """Parse a comma-separated ``document_ids`` query parameter into ints."""
        ids = []
        for chunk in raw_value.split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            try:
                ids.append(int(chunk))
            except ValueError as e:
                raise InvalidFieldType("document_ids", chunk) from e
        return ids


class CollectionDocumentsViewSet(OrgScopedServiceViewSetMixin, viewsets.GenericViewSet):
    """
    ViewSet for accessing documents within a specific collection.

    Nested route: /source-collections/{collection_id}/documents/
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KNOWLEDGE_SOURCES

    def get_queryset(self):
        collection_id = self.kwargs.get("collection_id")
        return DocumentMetadata.objects.filter(
            source_collection_id=collection_id,
            **{_DOCUMENT_ORG_PATH: self.get_active_org_id()},
        ).select_related("source_collection")

    def get_serializer_class(self):
        return DocumentListSerializer

    @extend_schema(**COLLECTION_DOCUMENTS_LIST_GET)
    def list(self, request, collection_id=None):
        try:
            collection_id = int(collection_id)
        except (ValueError, TypeError) as e:
            raise InvalidFieldType("collection_id", collection_id) from e

        # Collection must be in the active org and viewable by the caller (404 otherwise).
        collection = self.get_in_active_org_or_404(
            SourceCollection, collection_id, entity_action=Permission.READ
        )

        queryset = self.get_queryset()
        serializer = self.get_serializer(queryset, many=True)

        return Response(
            {
                "collection_id": collection.collection_id,
                "collection_name": collection.collection_name,
                "document_count": queryset.count(),
                "documents": serializer.data,
            },
            status=status.HTTP_200_OK,
        )
