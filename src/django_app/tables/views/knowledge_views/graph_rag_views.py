from ai_models.models import EmbeddingConfig, LLMConfig
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.gates import HasOrgPermission
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedServiceViewSetMixin
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.clients.knowledge import KnowledgeClient
from tables.exceptions import (
    CollectionNotFoundException,
    EmbedderNotFoundException,
    GraphRagDocumentNotFoundException,
    GraphRagNotFoundException,
    InvalidChunkParametersException,
    InvalidFieldType,
    InvalidGraphRagParametersException,
    LLMConfigNotFoundException,
    RagException,
)
from tables.models import SourceCollection
from tables.models.knowledge_models import GraphRag
from tables.serializers.graph_rag_serializers import (
    GraphRagCreateSerializer,
    GraphRagDetailSerializer,
    GraphRagDocumentIdsSerializer,
    GraphRagDocumentListSerializer,
    GraphRagIndexConfigUpdateSerializer,
    GraphRagSerializer,
    GraphRagTableDataQuerySerializer,
    GraphRagVisualizationQuerySerializer,
)
from tables.services.knowledge_services.graph_rag_service import GraphRagService
from tables.swagger_schemas.common_schemas import INTERNAL_SERVER_ERROR_500_RESPONSE
from tables.swagger_schemas.knowledge_schemas.graph_rag_schemas import (
    GRAPH_INDEX_READ_RESPONSES,
)

# ORM path from a GraphRag up to the owning collection's org.
_GRAPH_RAG_ORG_PATH = "base_rag_type__source_collection__org_id"


class GraphRagViewSet(OrgScopedServiceViewSetMixin, viewsets.GenericViewSet):
    """
    ViewSet for GraphRag operations.

    Endpoints:
    - POST /graph-rag/collections/{collection_id}/graph-rag/ - Create GraphRag (auto-adds all docs)
    - GET /graph-rag/collections/{collection_id}/graph-rag/ - Get GraphRag for collection
    - GET /graph-rag/{id}/ - Get GraphRag details
    - DELETE /graph-rag/{id}/ - Delete GraphRag
    - PUT /graph-rag/{id}/index-config/ - Update index configuration
    - POST /graph-rag/{id}/documents/bulk-delete/ - Remove documents (batch)
    - GET /graph-rag/{id}/documents/list/ - List documents
    - POST /graph-rag/{id}/documents/initialize/ - Re-add all docs from collection

    A graph RAG follows its collection: reading needs View on it, every change Edit.
    """

    # Read only by `utils.request_target.org_row`, which names the RAG in user-action and
    # plugin-activity records; this view scopes through `get_in_active_org_or_404`.
    org_filter_path = _GRAPH_RAG_ORG_PATH
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.KNOWLEDGE_SOURCES
    # Also the action each request needs on the collection (`_on_collection`).
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        "destroy": Permission.UPDATE,
        "create_or_update": Permission.UPDATE,
        "get_by_collection": Permission.READ,
        "update_index_config": Permission.UPDATE,
        "remove_documents": Permission.UPDATE,
        "delete_document": Permission.UPDATE,
        "list_documents": Permission.READ,
        "initialize_documents": Permission.UPDATE,
        "visualization": Permission.READ,
        "entity_detail": Permission.READ,
        "relationship_detail": Permission.READ,
        "table_data": Permission.READ,
        "table_summary": Permission.READ,
        "table_link_pairs": Permission.READ,
    }

    queryset = GraphRag.objects.all()
    serializer_class = GraphRagSerializer

    def get_queryset(self):
        if getattr(self, "swagger_fake_view", False):
            return GraphRag.objects.none()
        return super().get_queryset()

    def _on_collection(self) -> Permission:
        """The action this request needs on the collection: the one the gate asked for."""
        return self.rbac_action_map[self.action]

    def _assert_graph_rag_in_active_org(self, pk):
        self.get_in_active_org_or_404(
            GraphRag, int(pk), _GRAPH_RAG_ORG_PATH, entity_action=self._on_collection()
        )

    def get_serializer_class(self):
        if self.action == "create_or_update":
            return GraphRagCreateSerializer
        elif self.action == "retrieve":
            return GraphRagDetailSerializer
        elif self.action == "update_index_config":
            return GraphRagIndexConfigUpdateSerializer
        elif self.action == "remove_documents":
            return GraphRagDocumentIdsSerializer
        return GraphRagSerializer

    @action(
        detail=False,
        methods=["post"],
        url_path="collections/(?P<collection_id>[^/.]+)/graph-rag",
    )
    def create_or_update(self, request, collection_id=None):
        """
        Create new GraphRag or update existing one for a collection.

        URL: POST /graph-rag/collections/{collection_id}/graph-rag/

        Body:
        {
            "embedder_id": 1,
            "llm_id": 1
        }
        """
        try:
            collection_id = int(collection_id)
        except (ValueError, TypeError) as e:
            raise InvalidFieldType("collection_id", collection_id) from e

        # The collection must live in the active org and be editable by the caller.
        self.get_in_active_org_or_404(
            SourceCollection, collection_id, entity_action=self._on_collection()
        )

        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        embedder_id = serializer.validated_data["embedder_id"]
        llm_id = serializer.validated_data["llm_id"]
        # Referenced configs must belong to the active org (404 like a missing pk).
        self.get_in_active_org_or_404(EmbeddingConfig, embedder_id)
        self.get_in_active_org_or_404(LLMConfig, llm_id)

        try:
            graph_rag = GraphRagService.create_or_update_graph_rag(
                collection_id=collection_id,
                embedder_id=embedder_id,
                llm_id=llm_id,
                user=request.user,
            )

            response_serializer = GraphRagDetailSerializer(graph_rag)

            return Response(
                {
                    "message": "GraphRag configured successfully",
                    "graph_rag": response_serializer.data,
                },
                status=status.HTTP_200_OK,
            )

        except CollectionNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except EmbedderNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except LLMConfigNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except RagException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=False,
        methods=["get"],
        url_path="collections/(?P<collection_id>[^/.]+)/graph-rag",
    )
    def get_by_collection(self, request, collection_id=None):
        """
        Get GraphRag for a collection.

        URL: GET /graph-rag/collections/{collection_id}/graph-rag/
        """
        try:
            collection_id = int(collection_id)
        except (ValueError, TypeError) as e:
            raise InvalidFieldType("collection_id", collection_id) from e

        self.get_in_active_org_or_404(
            SourceCollection, collection_id, entity_action=self._on_collection()
        )

        graph_rag = GraphRagService.get_or_none_graph_rag_by_collection(collection_id)

        if not graph_rag:
            return Response(
                {"error": f"GraphRag not found for collection {collection_id}"},
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = GraphRagDetailSerializer(graph_rag)
        return Response(serializer.data)

    def retrieve(self, request, pk=None):
        """
        Get detailed GraphRag info including index config and documents.

        URL: GET /graph-rag/{id}/
        """
        self._assert_graph_rag_in_active_org(pk)
        try:
            graph_rag = GraphRagService.get_graph_rag(int(pk))

            serializer = GraphRagDetailSerializer(graph_rag)
            return Response(serializer.data)

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    def destroy(self, request, pk=None):
        """
        Delete GraphRag and all its configurations.

        URL: DELETE /graph-rag/{id}/
        """
        self._assert_graph_rag_in_active_org(pk)
        try:
            result = GraphRagService.delete_graph_rag(int(pk), user=request.user)

            return Response(
                {"message": "GraphRag deleted successfully", **result},
                status=status.HTTP_200_OK,
            )

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=["put"], url_path="index-config")
    def update_index_config(self, request, pk=None):
        """
        Update index configuration for GraphRag.
        Updates all nested configs (input, chunking, extract_graph, cluster_graph) in one request.

        URL: PUT /graph-rag/{id}/index-config/

        Body (all fields optional, at least one required):
        {
            "file_type": "text",
            "chunk_size": 1200,
            "chunk_overlap": 100,
            "chunk_strategy": "tokens",
            "entity_types": ["organization", "person", "geo", "event"],
            "max_gleanings": 1,
            "max_cluster_size": 10
        }
        """
        self._assert_graph_rag_in_active_org(pk)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            graph_rag = GraphRagService.update_index_config(
                graph_rag_id=int(pk),
                data=serializer.validated_data,
                user=request.user,
            )

            response_serializer = GraphRagDetailSerializer(graph_rag)

            return Response(
                {
                    "message": "Index configuration updated successfully",
                    "graph_rag": response_serializer.data,
                },
                status=status.HTTP_200_OK,
            )

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except InvalidChunkParametersException as e:
            return Response({"errors": e.errors}, status=status.HTTP_400_BAD_REQUEST)
        except InvalidGraphRagParametersException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)
        except RagException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=["post"], url_path="documents/bulk-delete")
    def remove_documents(self, request, pk=None):
        """
        Batch remove documents from GraphRag.

        URL: POST /graph-rag/{id}/documents/bulk-delete/

        Body:
        {
            "document_ids": [1, 2, 3]
        }
        """
        self._assert_graph_rag_in_active_org(pk)
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        document_ids = serializer.validated_data["document_ids"]

        try:
            result = GraphRagService.remove_documents_from_graph_rag(
                graph_rag_id=int(pk),
                document_ids=document_ids,
                user=request.user,
            )

            return Response(
                {
                    "message": f"Removed {result['removed_count']} document(s) from GraphRag",
                    **result,
                },
                status=status.HTTP_200_OK,
            )

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except RagException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @action(
        detail=True,
        methods=["delete"],
        url_path="documents/(?P<document_id>[^/.]+)",
    )
    def delete_document(self, request, pk=None, document_id=None):
        """
        Remove a single document from GraphRag.

        URL: DELETE /graph-rag/{id}/documents/{document_id}/
        """
        self._assert_graph_rag_in_active_org(pk)
        try:
            result = GraphRagService.delete_document(
                graph_rag_id=int(pk),
                document_id=int(document_id),
                user=request.user,
            )

            return Response(
                {
                    "message": f"Document {result['document_id']} removed from GraphRag",
                    **result,
                },
                status=status.HTTP_200_OK,
            )

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except GraphRagDocumentNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @action(detail=True, methods=["get"], url_path="documents/list")
    def list_documents(self, request, pk=None):
        """
        List all documents in GraphRag.

        URL: GET /graph-rag/{id}/documents/list/
        """
        self._assert_graph_rag_in_active_org(pk)
        try:
            documents = GraphRagService.get_documents_for_graph_rag(int(pk))
            serializer = GraphRagDocumentListSerializer(documents, many=True)
            return Response(
                {
                    "graph_rag_id": pk,
                    "total_documents": len(documents),
                    "documents": serializer.data,
                }
            )
        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)

    @extend_schema(
        request=None,
        responses={
            200: OpenApiResponse(description="All documents initialized"),
            404: OpenApiResponse(description="GraphRag not found"),
            500: INTERNAL_SERVER_ERROR_500_RESPONSE,
        },
    )
    def initialize_documents(self, request, pk=None):
        """
        Initialize GraphRag with all documents from collection.
        Adds all documents from the source collection that aren't already linked.

        URL: POST /graph-rag/{id}/documents/initialize/
        """
        self._assert_graph_rag_in_active_org(pk)
        try:
            result = GraphRagService.init_documents_from_collection(int(pk), user=request.user)

            message = (
                f"Initialized {result['added_count']} document(s)"
                if result["added_count"] > 0
                else "All documents already linked"
            )

            return Response(
                {
                    "message": message,
                    **result,
                },
                status=status.HTTP_200_OK,
            )

        except GraphRagNotFoundException as e:
            return Response({"error": str(e)}, status=status.HTTP_404_NOT_FOUND)
        except RagException as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

    @extend_schema(responses=GRAPH_INDEX_READ_RESPONSES)
    @action(detail=True, methods=["get"], url_path="table-summary")
    def table_summary(self, request, pk=None):
        """Proxy table summary (list of tables with row counts) from the knowledge_new service."""
        self._assert_graph_rag_in_active_org(pk)

        with KnowledgeClient() as client:
            data = client.get_table_summary(rag_id=int(pk))
        return Response(data)

    @extend_schema(responses=GRAPH_INDEX_READ_RESPONSES)
    @action(detail=False, methods=["get"], url_path="table-link-pairs")
    def table_link_pairs(self, request):
        """Proxy the allowed linked_to (subject -> targets) matrix from knowledge_new.

        The upstream body is a static per-service matrix with no per-rag variance,
        so this endpoint carries no rag id. RBAC still gates it by READ on
        KNOWLEDGE_SOURCES in the active org; there is no per-rag org check, and no
        check on a collection, because none is identified.
        """
        with KnowledgeClient() as client:
            data = client.get_table_link_pairs()
        # Body is a static mapping — cache for an hour so the browser stops hitting
        # the Django proxy every time the user opens the link-to picker. `private`
        # because the endpoint is behind org-level auth: shared caches must not pool
        # responses across principals, even though the body is the same today.
        return Response(data, headers={"Cache-Control": "private, max-age=3600"})

    @extend_schema(
        parameters=[GraphRagTableDataQuerySerializer],
        responses=GRAPH_INDEX_READ_RESPONSES,
    )
    @action(detail=True, methods=["get"], url_path="tables/(?P<table_name>[a-z_]+)")
    def table_data(self, request, pk=None, table_name=None):
        """Proxy paginated parquet table data from the knowledge_new service."""
        self._assert_graph_rag_in_active_org(pk)

        query = GraphRagTableDataQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)

        with KnowledgeClient() as client:
            data = client.get_table_data(
                rag_id=int(pk),
                table_name=table_name,
                page=query.validated_data["page"],
                page_size=query.validated_data["page_size"],
                search=query.validated_data.get("search") or None,
                search_scope=query.validated_data.get("search_scope"),
                filter_column=query.validated_data.get("filter_column"),
                filter_value=query.validated_data.get("filter_value"),
                linked_to_type=query.validated_data.get("linked_to_type"),
                linked_to_id=query.validated_data.get("linked_to_id"),
            )
        return Response(data)

    @extend_schema(
        parameters=[GraphRagVisualizationQuerySerializer],
        responses=GRAPH_INDEX_READ_RESPONSES,
    )
    @action(detail=True, methods=["get"], url_path="visualization")
    def visualization(self, request, pk=None):
        """Proxy graph visualization data from the knowledge_new service."""
        self._assert_graph_rag_in_active_org(pk)

        query = GraphRagVisualizationQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)

        with KnowledgeClient() as client:
            data = client.get_visualization(
                rag_id=int(pk),
                max_entities=query.validated_data.get("max_entities"),
                search=query.validated_data.get("search") or None,
                page=query.validated_data.get("page"),
                page_count=query.validated_data.get("page_count"),
            )
        return Response(data)

    @extend_schema(responses=GRAPH_INDEX_READ_RESPONSES)
    @action(
        detail=True,
        methods=["get"],
        url_path="entity/(?P<entity_id>[^/.]+)",
    )
    def entity_detail(self, request, pk=None, entity_id=None):
        """Proxy entity description lookup to the knowledge_new service."""
        self._assert_graph_rag_in_active_org(pk)

        with KnowledgeClient() as client:
            data = client.get_entity_detail(rag_id=int(pk), entity_id=entity_id)
        return Response(data)

    @extend_schema(responses=GRAPH_INDEX_READ_RESPONSES)
    @action(
        detail=True,
        methods=["get"],
        url_path="relationship/(?P<relationship_id>[^/.]+)",
    )
    def relationship_detail(self, request, pk=None, relationship_id=None):
        """Proxy relationship description lookup to the knowledge_new service."""
        self._assert_graph_rag_in_active_org(pk)

        with KnowledgeClient() as client:
            data = client.get_relationship_detail(rag_id=int(pk), relationship_id=relationship_id)
        return Response(data)
