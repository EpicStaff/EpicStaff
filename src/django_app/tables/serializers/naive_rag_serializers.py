from rest_framework import serializers
from tables.constants.knowledge_constants import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    DEFAULT_CHUNK_STRATEGY,
    MAX_CHUNK_OVERLAP,
    MAX_CHUNK_SIZE,
    MIN_CHUNK_OVERLAP,
    MIN_CHUNK_SIZE,
    SEARCH_LIMIT_MAX,
    SEARCH_LIMIT_MIN,
    SIMILARITY_THRESHOLD_MAX,
    SIMILARITY_THRESHOLD_MIN,
    UNIVERSAL_STRATEGIES,
)
from tables.models.knowledge_models import (
    NaiveRag,
    NaiveRagChunk,
    NaiveRagDocumentConfig,
    NaiveRagPreviewChunk,
    NaiveRagSearchConfig,
)
from tables.serializers.knowledge_serializers import BaseRagTypeSerializer
from tables.services.knowledge_services.chunking_rules import chunk_size_and_overlap_errors
from tables.validators.finite_number_validator import validate_finite_number


class NaiveRagSerializer(serializers.ModelSerializer):
    """
    Serializer for NaiveRag details.
    Used for displaying NaiveRag information.
    """

    base_rag_type = BaseRagTypeSerializer(read_only=True)
    embedder_name = serializers.CharField(source="embedder.name", read_only=True)
    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )

    class Meta:
        model = NaiveRag
        fields = [
            "naive_rag_id",
            "base_rag_type",
            "embedder",
            "embedder_name",
            "rag_status",
            "outdated_reasons",
            "indexing_usage",
            "collection_id",
            "error_message",
            "created_at",
            "updated_at",
            "indexed_at",
        ]
        read_only_fields = fields


class ChunkDefaultsSerializer(serializers.Serializer):
    """Chunk settings of the document configs a request creates.

    Only strategies every file type allows are accepted, so no document is left without
    a config. A missing field takes the app default.
    """

    chunk_strategy = serializers.ChoiceField(
        choices=sorted(UNIVERSAL_STRATEGIES),
        default=DEFAULT_CHUNK_STRATEGY,
        help_text="Chunking strategy of the new document configs.",
    )
    chunk_size = serializers.IntegerField(
        min_value=MIN_CHUNK_SIZE,
        max_value=MAX_CHUNK_SIZE,
        default=DEFAULT_CHUNK_SIZE,
        help_text="Chunk size of the new document configs.",
    )
    chunk_overlap = serializers.IntegerField(
        min_value=MIN_CHUNK_OVERLAP,
        max_value=MAX_CHUNK_OVERLAP,
        default=DEFAULT_CHUNK_OVERLAP,
        help_text="Chunk overlap of the new document configs; at most half of the chunk size.",
    )

    def validate(self, attrs):
        # The configs these settings create skip `validate_chunking_settings`, so the
        # size-overlap rule is applied here, from the one place that owns it.
        errors = chunk_size_and_overlap_errors(
            attrs["chunk_size"],
            attrs["chunk_overlap"],
            size_bounds=(MIN_CHUNK_SIZE, MAX_CHUNK_SIZE),
            overlap_bounds=(MIN_CHUNK_OVERLAP, MAX_CHUNK_OVERLAP),
        )
        if errors:
            raise serializers.ValidationError(
                {error["field"]: [error["reason"]] for error in errors}
            )
        return attrs


class NaiveRagCreateUpdateSerializer(ChunkDefaultsSerializer):
    """
    Serializer for creating/updating NaiveRag.

    The chunk settings apply only when the request creates the RAG; switching the
    embedder of an existing RAG keeps its document configs as they are. They are
    validated either way: whether the RAG exists is the service's to find out.
    """

    embedder_id = serializers.IntegerField(required=True, help_text="ID of the embedder to use")

    def validate_embedder_id(self, value):
        """Validate embedder_id is positive."""
        if value <= 0:
            raise serializers.ValidationError("embedder_id must be positive")
        return value


class DocumentConfigSerializer(serializers.ModelSerializer):
    """
    Serializer for displaying document configuration.
    """

    document_id = serializers.IntegerField(source="document.document_id", read_only=True)
    file_name = serializers.CharField(source="document.file_name", read_only=True)

    class Meta:
        model = NaiveRagDocumentConfig
        fields = [
            "naive_rag_document_id",
            "document_id",
            "file_name",
            "chunk_strategy",
            "chunk_size",
            "chunk_overlap",
            "additional_params",
            "status",
            "outdated_reasons",
            "error_message",
            "failed_at",
            "total_chunks",
            "total_embeddings",
            "created_at",
            "processed_at",
        ]
        read_only_fields = fields


class DocumentConfigWithErrorsSerializer(serializers.ModelSerializer):
    """
    Serializer for displaying document configuration with validation errors.
    Used in bulk update responses to show which configs failed and why.
    """

    document_id = serializers.IntegerField(source="document.document_id", read_only=True)
    file_name = serializers.CharField(source="document.file_name", read_only=True)
    errors = serializers.SerializerMethodField()

    class Meta:
        model = NaiveRagDocumentConfig
        fields = [
            "naive_rag_document_id",
            "document_id",
            "file_name",
            "chunk_strategy",
            "chunk_size",
            "chunk_overlap",
            "additional_params",
            "status",
            "outdated_reasons",
            "error_message",
            "failed_at",
            "total_chunks",
            "total_embeddings",
            "created_at",
            "processed_at",
            "errors",
        ]
        read_only_fields = [
            "naive_rag_document_id",
            "document_id",
            "file_name",
            "chunk_strategy",
            "chunk_size",
            "chunk_overlap",
            "additional_params",
            "status",
            "outdated_reasons",
            "error_message",
            "failed_at",
            "total_chunks",
            "total_embeddings",
            "created_at",
            "processed_at",
        ]

    def get_errors(self, obj):
        """
        Get validation errors for this config from context.
        Returns empty list if no errors.
        """
        config_errors = self.context.get("config_errors", {})
        return config_errors.get(obj.naive_rag_document_id, [])


class DocumentConfigUpdateSerializer(serializers.Serializer):
    """
    Serializer for updating document config.
    All fields optional - only updates provided fields.
    """

    chunk_size = serializers.IntegerField(
        required=False,
        min_value=MIN_CHUNK_SIZE,
        max_value=MAX_CHUNK_SIZE,
        help_text="New chunk size",
    )
    chunk_overlap = serializers.IntegerField(
        required=False,
        min_value=MIN_CHUNK_OVERLAP,
        max_value=MAX_CHUNK_OVERLAP,
        help_text="New chunk overlap",
    )
    chunk_strategy = serializers.ChoiceField(
        required=False,
        choices=NaiveRagDocumentConfig.ChunkStrategy.choices,
        help_text="New chunking strategy",
    )
    additional_params = serializers.JSONField(required=False, help_text="New additional parameters")

    def validate(self, attrs):
        """Ensure at least one field is provided."""
        if not attrs:
            raise serializers.ValidationError("At least one field must be provided for update")
        return attrs


class NaiveRagDetailSerializer(serializers.ModelSerializer):
    """
    Detailed serializer for NaiveRag with document configs.
    """

    base_rag_type = BaseRagTypeSerializer(read_only=True)
    embedder_name = serializers.CharField(source="embedder.name", read_only=True)
    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )
    collection_name = serializers.CharField(
        source="base_rag_type.source_collection.collection_name", read_only=True
    )
    document_configs = DocumentConfigSerializer(
        source="naive_rag_configs", many=True, read_only=True
    )
    total_documents = serializers.SerializerMethodField()
    configured_documents = serializers.SerializerMethodField()

    class Meta:
        model = NaiveRag
        fields = [
            "naive_rag_id",
            "base_rag_type",
            "embedder",
            "embedder_name",
            "rag_status",
            "outdated_reasons",
            "collection_id",
            "collection_name",
            "total_documents",
            "configured_documents",
            "document_configs",
            "error_message",
            "created_at",
            "updated_at",
            "indexed_at",
        ]
        read_only_fields = fields

    def get_total_documents(self, obj):
        """Get total documents in collection."""
        return obj.base_rag_type.source_collection.documents.count()

    def get_configured_documents(self, obj):
        """Get count of configured documents."""
        return obj.naive_rag_configs.count()


class DocumentConfigBulkUpdateSerializer(serializers.Serializer):
    id = serializers.IntegerField(
        required=True,
        help_text="Primary Key of Document Config.",
    )

    chunk_size = serializers.IntegerField(
        required=False,
        min_value=MIN_CHUNK_SIZE,
        max_value=MAX_CHUNK_SIZE,
        help_text="New chunk size (applied to all selected configs)",
    )
    chunk_overlap = serializers.IntegerField(
        required=False,
        min_value=MIN_CHUNK_OVERLAP,
        max_value=MAX_CHUNK_OVERLAP,
        help_text="New chunk overlap (applied to all selected configs)",
    )
    chunk_strategy = serializers.ChoiceField(
        required=False,
        choices=NaiveRagDocumentConfig.ChunkStrategy.choices,
        help_text="New chunking strategy (applied to all selected configs)",
    )
    additional_params = serializers.JSONField(
        required=False,
        help_text="New additional parameters (applied to all selected configs)",
    )

    default_error_messages = {
        "empty_data_to_update": "At least one field must be provided to update config id={id}",
    }

    def validate(self, attrs):
        if not any(f in attrs for f in self.fields if f != "id"):
            self.fail("empty_data_to_update", id=attrs["id"])
        return attrs


class DocumentConfigEstimateOverrideSerializer(DocumentConfigBulkUpdateSerializer):
    """Unsaved chunking settings for one document, as the bulk update would receive them.

    Reuses the bulk update field validation; only the key naming the config differs.
    """

    id = None
    document_config_id = serializers.IntegerField(
        min_value=1,
        help_text="Primary Key of the Document Config the settings apply to.",
    )

    default_error_messages = {
        "empty_data_to_update": ("At least one field must be provided to estimate config id={id}"),
    }

    def validate(self, attrs):
        if not any(f in attrs for f in self.fields if f != "document_config_id"):
            self.fail("empty_data_to_update", id=attrs["document_config_id"])
        return attrs


class DocumentConfigBulkDeleteSerializer(serializers.Serializer):
    """
    Serializer for bulk deleting document configs.
    Deletes multiple configs by their config IDs.
    """

    config_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=True,
        allow_empty=False,
        help_text="List of naive_rag_document_config IDs to delete",
    )

    def validate_config_ids(self, value):
        """Validate config_ids list is not empty."""
        if not value:
            raise serializers.ValidationError("config_ids list cannot be empty")
        # Remove duplicates
        return list(set(value))


class NaiveRagChunkSerializer(serializers.ModelSerializer):
    """Serializer for indexed chunks."""

    class Meta:
        model = NaiveRagChunk
        fields = [
            "chunk_id",
            "text",
            "chunk_index",
            "token_count",
            "overlap_start_index",
            "overlap_end_index",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields


class NaiveRagPreviewChunkSerializer(serializers.ModelSerializer):
    """Serializer for preview chunks."""

    class Meta:
        model = NaiveRagPreviewChunk
        fields = [
            "preview_chunk_id",
            "text",
            "chunk_index",
            "token_count",
            "overlap_start_index",
            "overlap_end_index",
            "metadata",
            "created_at",
        ]
        read_only_fields = fields


class ChunkingResponseSerializer(serializers.Serializer):
    """
    Response serializer for process-chunking endpoint.
    """

    chunking_job_id = serializers.CharField()
    naive_rag_id = serializers.IntegerField()
    document_config_id = serializers.IntegerField()
    status = serializers.CharField()  # "completed", "failed", "cancelled", "timeout"
    chunk_count = serializers.IntegerField(allow_null=True)
    message = serializers.CharField(allow_null=True, allow_blank=True)
    elapsed_time = serializers.FloatField(allow_null=True, help_text="Chunking duration in seconds")


class ChunkPreviewResponseSerializer(serializers.Serializer):
    """
    Response serializer for GET chunks endpoint.
    Supports pagination for endless scrolling.
    """

    naive_rag_id = serializers.IntegerField()
    document_config_id = serializers.IntegerField()
    status = serializers.CharField()
    total_chunks = serializers.IntegerField()
    limit = serializers.IntegerField()
    offset = serializers.IntegerField()
    chunks = serializers.ListField(child=serializers.DictField())


class NaiveRagLightSerializer(serializers.ModelSerializer):
    """Lightweight serializer for dropdown lists."""

    collection_id = serializers.IntegerField(
        source="base_rag_type.source_collection_id", read_only=True
    )

    class Meta:
        model = NaiveRag
        fields = [
            "naive_rag_id",
            "rag_status",
            "collection_id",
            "created_at",
            "indexed_at",
        ]
        read_only_fields = fields


class AssignRagSerializer(serializers.Serializer):
    """Input serializer for assign-rag action."""

    naive_rag_id = serializers.IntegerField(required=True)


class NaiveRagSearchConfigSerializer(serializers.ModelSerializer):
    class Meta:
        model = NaiveRagSearchConfig
        fields = ["search_limit", "similarity_threshold", "is_suggested"]


class NaiveSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for naive RAG search config."""

    search_limit = serializers.IntegerField(
        required=False,
        min_value=SEARCH_LIMIT_MIN,
        max_value=SEARCH_LIMIT_MAX,
        help_text=f"Number of chunks to retrieve ({SEARCH_LIMIT_MIN}-{SEARCH_LIMIT_MAX})",
    )
    similarity_threshold = serializers.FloatField(
        required=False,
        min_value=SIMILARITY_THRESHOLD_MIN,
        max_value=SIMILARITY_THRESHOLD_MAX,
        help_text="Similarity threshold for search (0.0-1.0)",
        validators=[validate_finite_number],
    )
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )


class ChunkSearchRequestSerializer(serializers.Serializer):
    """Query params for NaiveRagChunkSearchView."""

    q = serializers.CharField(
        required=True,
        trim_whitespace=False,
        help_text="Search query (case-insensitive substring match, spaces preserved)",
    )
    limit = serializers.IntegerField(
        required=False,
        min_value=0,
        help_text="Max number of chunk IDs to return",
    )
    offset = serializers.IntegerField(
        required=False,
        min_value=0,
        default=0,
        help_text="Number of chunk IDs to skip",
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        default_limit = self.context.get("default_limit")
        if default_limit is not None:
            self.fields["limit"].default = default_limit

    def validate_limit(self, value):
        max_limit = self.context.get("max_limit")
        if max_limit is not None:
            return min(value, max_limit)
        return value


class ChunkSearchResponseSerializer(serializers.Serializer):
    """Response serializer for chunk search endpoint."""

    naive_rag_id = serializers.IntegerField()
    document_config_id = serializers.IntegerField()
    query = serializers.CharField()
    total_matches = serializers.IntegerField()
    limit = serializers.IntegerField()
    offset = serializers.IntegerField()
    preview_chunk_ids = serializers.ListField(child=serializers.IntegerField())


class PreviewChunksByIdsRequestSerializer(serializers.Serializer):
    """Request serializer for fetching preview chunks by a list of ids."""

    preview_chunk_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=True,
        allow_empty=False,
        help_text="List of preview_chunk_id values to fetch",
    )


class PreviewChunksByIdsResponseSerializer(serializers.Serializer):
    """Response serializer for fetching preview chunks by a list of ids."""

    naive_rag_id = serializers.IntegerField()
    document_config_id = serializers.IntegerField()
    total = serializers.IntegerField()
    chunks = NaiveRagPreviewChunkSerializer(many=True)


class ChunkingConfigSerializer(serializers.Serializer):
    """A document's complete chunking settings, checked for type and range.

    The rules that span fields or need the document (overlap against size, strategy
    for the file type, chunker parameters) are `NaiveRagService.validate_chunking_settings`,
    which every caller runs on the validated data.
    """

    chunk_strategy = serializers.ChoiceField(choices=NaiveRagDocumentConfig.ChunkStrategy.choices)
    chunk_size = serializers.IntegerField(
        min_value=MIN_CHUNK_SIZE,
        max_value=MAX_CHUNK_SIZE,
    )
    chunk_overlap = serializers.IntegerField(
        min_value=MIN_CHUNK_OVERLAP,
        max_value=MAX_CHUNK_OVERLAP,
    )
    additional_params = serializers.JSONField(default=dict)
