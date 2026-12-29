from rest_framework import serializers

from knowledge.constants import (
    GRAPH_LINKED_TO_ID_MAX_LENGTH,
    GRAPH_LINKED_TO_TYPE_CHOICES,
    GRAPH_SEARCH_MAX_LENGTH,
    GRAPH_SEARCH_SCOPE_CHOICES,
    GRAPH_TABLE_DEFAULT_PAGE,
    GRAPH_TABLE_DEFAULT_PAGE_SIZE,
    GRAPH_TABLE_MAX_PAGE_SIZE,
    GRAPH_TABLE_MIN_PAGE,
    GRAPH_TABLE_MIN_PAGE_SIZE,
    GRAPH_VISUALIZATION_MAX_MAX_ENTITIES,
    GRAPH_VISUALIZATION_MAX_PAGE_COUNT,
    GRAPH_VISUALIZATION_MIN_MAX_ENTITIES,
    GRAPHRAG_MAX_CHUNK_OVERLAP,
    GRAPHRAG_MAX_CHUNK_SIZE,
    GRAPHRAG_MAX_MAX_CLUSTER_SIZE,
    GRAPHRAG_MAX_MAX_GLEANINGS,
    GRAPHRAG_MIN_CHUNK_OVERLAP,
    GRAPHRAG_MIN_CHUNK_SIZE,
    GRAPHRAG_MIN_MAX_CLUSTER_SIZE,
    GRAPHRAG_MIN_MAX_GLEANINGS,
)
from knowledge.models import (
    GraphRag,
    GraphRagChunkStrategyType,
    GraphRagDocument,
    GraphRagIndexConfig,
    GraphRagInputFileType,
)
from knowledge.serializers.knowledge_serializers import BaseRagTypeSerializer


class GraphRagCreateSerializer(serializers.Serializer):
    """
    Serializer for creating GraphRag.
    """

    embedder_id = serializers.IntegerField(required=True, help_text="ID of the embedder to use")
    llm_id = serializers.IntegerField(
        required=True, help_text="ID of the LLM config to use for entity extraction"
    )

    def validate_embedder_id(self, value):
        """Validate embedder_id is positive."""
        if value <= 0:
            raise serializers.ValidationError("embedder_id must be positive")
        return value

    def validate_llm_id(self, value):
        """Validate llm_id is positive."""
        if value <= 0:
            raise serializers.ValidationError("llm_id must be positive")
        return value


class GraphRagIndexConfigSerializer(serializers.ModelSerializer):
    """Serializer for GraphRagIndexConfig."""

    class Meta:
        model = GraphRagIndexConfig
        fields = [
            "id",
            # Input config
            "file_type",
            # Chunking config
            "chunk_size",
            "chunk_overlap",
            "chunk_strategy",
            # Entity extraction config
            "entity_types",
            "max_gleanings",
            # Cluster config
            "max_cluster_size",
        ]
        read_only_fields = fields


class GraphRagSerializer(serializers.ModelSerializer):
    """
    Serializer for GraphRag details.
    Used for displaying GraphRag information.
    """

    base_rag_type = BaseRagTypeSerializer(read_only=True)
    embedder_name = serializers.CharField(source="embedder.custom_name", read_only=True)
    llm_name = serializers.CharField(source="llm.custom_name", read_only=True)
    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )

    class Meta:
        model = GraphRag
        fields = [
            "graph_rag_id",
            "base_rag_type",
            "embedder",
            "embedder_name",
            "llm",
            "llm_name",
            "rag_status",
            "outdated_reasons",
            "indexing_usage",
            "collection_id",
            "error_message",
            "created_at",
            "updated_at",
            "processed_at",
        ]
        read_only_fields = fields


class GraphRagDocumentSerializer(serializers.ModelSerializer):
    """Serializer for GraphRagDocument."""

    document_id = serializers.IntegerField(source="document.document_id", read_only=True)
    file_name = serializers.CharField(source="document.file_name", read_only=True)
    file_type = serializers.CharField(source="document.file_type", read_only=True)
    file_size = serializers.IntegerField(source="document.file_size", read_only=True)

    class Meta:
        model = GraphRagDocument
        fields = [
            "graph_rag_document_id",
            "document_id",
            "file_name",
            "file_type",
            "file_size",
            "created_at",
        ]
        read_only_fields = fields


class GraphRagDetailSerializer(serializers.ModelSerializer):
    """
    Detailed serializer for GraphRag with index config and documents.
    """

    base_rag_type = BaseRagTypeSerializer(read_only=True)
    embedder_name = serializers.CharField(source="embedder.custom_name", read_only=True)
    llm_name = serializers.CharField(source="llm.custom_name", read_only=True)
    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )
    collection_name = serializers.CharField(
        source="base_rag_type.source_collection.collection_name", read_only=True
    )
    index_config = GraphRagIndexConfigSerializer(read_only=True)
    total_documents_in_collection = serializers.SerializerMethodField()
    documents_in_graph_rag = serializers.SerializerMethodField()
    processing_document_ids = serializers.ListSerializer(
        source="indexing_document_config_ids",
        child=serializers.IntegerField(),
        allow_empty=True,
    )

    class Meta:
        model = GraphRag
        fields = [
            "graph_rag_id",
            "base_rag_type",
            "embedder",
            "embedder_name",
            "llm",
            "llm_name",
            "rag_status",
            "outdated_reasons",
            "indexing_usage",
            "collection_id",
            "collection_name",
            "processing_document_ids",
            "index_config",
            "total_documents_in_collection",
            "documents_in_graph_rag",
            "error_message",
            "created_at",
            "updated_at",
            "processed_at",
        ]
        read_only_fields = fields

    def get_total_documents_in_collection(self, obj):
        """Get total documents in collection."""
        return obj.base_rag_type.source_collection.documents.count()

    def get_documents_in_graph_rag(self, obj):
        """Get count of documents in GraphRag."""
        return obj.graph_rag_documents.count()


class GraphRagIndexConfigUpdateSerializer(serializers.Serializer):
    """
    Serializer for updating GraphRag index configuration.
    All fields optional - only updates provided fields.
    Updates all nested configs in one request.
    """

    # Input config
    file_type = serializers.ChoiceField(
        required=False,
        choices=GraphRagInputFileType.choices,
        help_text="Input file type (csv, text, json)",
    )

    # Chunking config
    chunk_size = serializers.IntegerField(
        required=False,
        min_value=GRAPHRAG_MIN_CHUNK_SIZE,
        max_value=GRAPHRAG_MAX_CHUNK_SIZE,
        help_text=f"Chunk size ({GRAPHRAG_MIN_CHUNK_SIZE}-{GRAPHRAG_MAX_CHUNK_SIZE})",
    )
    chunk_overlap = serializers.IntegerField(
        required=False,
        min_value=GRAPHRAG_MIN_CHUNK_OVERLAP,
        max_value=GRAPHRAG_MAX_CHUNK_OVERLAP,
        help_text=f"Chunk overlap ({GRAPHRAG_MIN_CHUNK_OVERLAP}-{GRAPHRAG_MAX_CHUNK_OVERLAP})",
    )
    chunk_strategy = serializers.ChoiceField(
        required=False,
        choices=GraphRagChunkStrategyType.choices,
        help_text="Chunking strategy (tokens, sentence)",
    )

    # Extract graph config
    entity_types = serializers.ListField(
        required=False,
        child=serializers.CharField(),
        allow_empty=False,
        help_text="List of entity types to extract",
    )
    max_gleanings = serializers.IntegerField(
        required=False,
        min_value=GRAPHRAG_MIN_MAX_GLEANINGS,
        max_value=GRAPHRAG_MAX_MAX_GLEANINGS,
        help_text=f"Maximum gleanings ({GRAPHRAG_MIN_MAX_GLEANINGS}-{GRAPHRAG_MAX_MAX_GLEANINGS})",
    )

    # Cluster graph config
    max_cluster_size = serializers.IntegerField(
        required=False,
        min_value=GRAPHRAG_MIN_MAX_CLUSTER_SIZE,
        max_value=GRAPHRAG_MAX_MAX_CLUSTER_SIZE,
        help_text=f"Maximum cluster size ({GRAPHRAG_MIN_MAX_CLUSTER_SIZE}-{GRAPHRAG_MAX_MAX_CLUSTER_SIZE})",
    )

    def validate(self, attrs):
        """Ensure at least one field is provided."""
        # The overlap rule spans the stored config, so `GraphRagService.validate_chunk_params`
        # checks it on the merged values.
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided for update")
        return attrs


class GraphRagDocumentIdsSerializer(serializers.Serializer):
    """
    Serializer for adding/removing documents from GraphRag.
    """

    document_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=True,
        allow_empty=False,
        help_text="List of document IDs to add/remove",
    )

    def validate_document_ids(self, value):
        """Remove duplicates."""
        return list(set(value))


class GraphRagLightSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown lists."""

    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )

    class Meta:
        model = GraphRag
        fields = [
            "graph_rag_id",
            "rag_status",
            "collection_id",
            "created_at",
            "processed_at",
        ]
        read_only_fields = fields


class GraphRagDocumentListSerializer(serializers.Serializer):
    graph_rag_document_id = serializers.IntegerField()
    document_id = serializers.IntegerField()
    file_name = serializers.CharField(source="document.file_name")
    file_size = serializers.IntegerField(source="document.file_size")
    status = serializers.CharField()
    created_at = serializers.DateTimeField()


def _graph_search_field() -> serializers.CharField:
    # The search is matched as plain text, so surrounding whitespace is part of it.
    return serializers.CharField(
        max_length=GRAPH_SEARCH_MAX_LENGTH,
        required=False,
        allow_blank=True,
        trim_whitespace=False,
        help_text="Plain-text, case-insensitive filter. Empty means no filter.",
    )


class GraphRagTableDataQuerySerializer(serializers.Serializer):
    """Query parameters of the graph index table data endpoint."""

    page = serializers.IntegerField(
        min_value=GRAPH_TABLE_MIN_PAGE, default=GRAPH_TABLE_DEFAULT_PAGE
    )
    page_size = serializers.IntegerField(
        min_value=GRAPH_TABLE_MIN_PAGE_SIZE,
        max_value=GRAPH_TABLE_MAX_PAGE_SIZE,
        default=GRAPH_TABLE_DEFAULT_PAGE_SIZE,
    )
    search = _graph_search_field()
    # Which columns `search` matches. `all` (default) scans every user-facing column; `identity`
    # restricts to id + the table's label column — used by the linked-to picker so body-text
    # hits do not surface rows the user did not ask for.
    search_scope = serializers.ChoiceField(
        choices=GRAPH_SEARCH_SCOPE_CHOICES,
        required=False,
        default="all",
        help_text=(
            "Which columns `search` matches: `all` (default) scans every user-facing column; "
            "`identity` restricts to id + the per-table label column (used by the linked-to picker)."
        ),
    )
    # Exact-match filter: both parts must be sent together. knowledge_new validates the column name
    # against the table's user-facing columns and 400s on an unknown column or a half-set pair.
    filter_column = serializers.CharField(
        required=False,
        allow_blank=False,
        max_length=GRAPH_SEARCH_MAX_LENGTH,
        help_text="Exact-match filter column. Must be sent together with filter_value.",
    )
    filter_value = serializers.CharField(
        required=False,
        allow_blank=True,
        trim_whitespace=False,
        max_length=GRAPH_SEARCH_MAX_LENGTH,
        help_text="Exact-match filter value. Must be sent together with filter_column.",
    )
    # Graph-relation filter: keep rows linked to one row of another graph index table.
    # Both parts must be sent together; applied before `filter_column` and `search`.
    linked_to_type = serializers.ChoiceField(
        choices=GRAPH_LINKED_TO_TYPE_CHOICES,
        required=False,
        help_text=(
            "Graph index table the picked row belongs to. Must be sent together with linked_to_id."
        ),
    )
    linked_to_id = serializers.CharField(
        required=False,
        allow_blank=False,
        max_length=GRAPH_LINKED_TO_ID_MAX_LENGTH,
        help_text="Id of the row to be linked to. Must be sent together with linked_to_type.",
    )

    def validate(self, attrs: dict) -> dict:
        has_column = "filter_column" in attrs
        has_value = "filter_value" in attrs
        if has_column != has_value:
            raise serializers.ValidationError(
                "filter_column and filter_value must be sent together."
            )
        has_link_type = "linked_to_type" in attrs
        has_link_id = "linked_to_id" in attrs
        if has_link_type != has_link_id:
            raise serializers.ValidationError(
                "linked_to_type and linked_to_id must be sent together."
            )
        return attrs


class GraphRagVisualizationQuerySerializer(serializers.Serializer):
    """Query parameters of the graph visualization endpoint."""

    max_entities = serializers.IntegerField(
        min_value=GRAPH_VISUALIZATION_MIN_MAX_ENTITIES,
        max_value=GRAPH_VISUALIZATION_MAX_MAX_ENTITIES,
        required=False,
        help_text=(
            "Most entities to return per page: search matches first, then the highest degree. "
            "Omitted means knowledge_new's default limit applies."
        ),
    )
    search = _graph_search_field()
    page = serializers.IntegerField(
        min_value=0,
        required=False,
        help_text="Zero-based page index; must be less than page_count.",
    )
    page_count = serializers.IntegerField(
        min_value=1,
        max_value=GRAPH_VISUALIZATION_MAX_PAGE_COUNT,
        required=False,
        help_text=(
            "Number of pages the top pool is partitioned into. The pool is "
            "max_entities * page_count entities; each page returns its slice and share of edges."
        ),
    )

    def validate(self, attrs: dict) -> dict:
        page = attrs.get("page")
        page_count = attrs.get("page_count")
        if page is None and page_count is None:
            return attrs
        if page is None or page_count is None:
            raise serializers.ValidationError("page and page_count must be sent together.")
        if page >= page_count:
            raise serializers.ValidationError("page must be less than page_count.")
        return attrs
