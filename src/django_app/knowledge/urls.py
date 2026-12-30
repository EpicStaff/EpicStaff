from django.urls import include, path
from rest_framework.routers import SimpleRouter

from knowledge.views.collection_management_views import SourceCollectionViewSet
from knowledge.views.document_management_views import (
    CollectionDocumentsViewSet,
    DocumentManagementViewSet,
    DocumentViewSet,
)
from knowledge.views.graph_rag_views import GraphRagViewSet
from knowledge.views.naive_rag_views import (
    CancelNaiveRagDocumentChunkingView,
    NaiveRagChunkPreviewView,
    NaiveRagChunkSearchView,
    NaiveRagChunkViewSet,
    NaiveRagDocumentConfigViewSet,
    NaiveRagPreviewChunkBulkByIdsView,
    NaiveRagViewSet,
    ProcessNaiveRagDocumentChunkingView,
)
from knowledge.views.rag_indexing_views import (
    CancelRagIndexingView,
    ProcessRagIndexingEstimateView,
    ProcessRagIndexingView,
)
from knowledge.views.search_config_views import (
    GraphRagSuggestParamsView,
    NaiveRagSuggestParamsView,
)

router = SimpleRouter()
router.register(r"source-collections", SourceCollectionViewSet, basename="sourcecollection")
router.register(r"documents", DocumentViewSet, basename="document")
router.register(r"naive-rag-document-chunks", NaiveRagChunkViewSet)

urlpatterns = [
    # Before the router: its document detail route would take "bulk-delete" for an id.
    path(
        "documents/bulk-delete/",
        DocumentManagementViewSet.as_view({"post": "bulk_delete"}),
        name="document-bulk-delete",
    ),
    path(
        "source-collections/<str:collection_id>/documents/",
        CollectionDocumentsViewSet.as_view({"get": "list"}),
        name="collection-documents",
    ),
    path("", include(router.urls)),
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
        "naive-rag/suggest-search-params/",
        NaiveRagSuggestParamsView.as_view(),
        name="naive-rag-suggest-search-params",
    ),
    path(
        "graph-rag/suggest-search-params/",
        GraphRagSuggestParamsView.as_view(),
        name="graph-rag-suggest-search-params",
    ),
]
