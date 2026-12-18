import itertools
from collections import defaultdict

from django.db import DatabaseError
from django.db.models import Count, Exists, F, OuterRef
from drf_spectacular.utils import extend_schema_field
from loguru import logger
from rbac.access.entity_permissions.registry import kind_for
from rbac.authorship import AuthorSummarySerializerMixin, LastEditFieldsSerializerMixin
from rbac.serializers.entity_permission_fields import EntityActionsAllowedSerializerMixin
from rest_framework import serializers
from tables.constants.knowledge_constants import DocumentContentScope
from tables.models.knowledge_models import (
    BaseRagType,
    DocumentMetadata,
    GraphRag,
    NaiveRag,
    SourceCollection,
)
from tables.models.knowledge_models.collection_models import clean_collection_description
from tables.serializers.utils.bulk_ids import BulkIdListField
from tables.serializers.utils.reference_names import _shown_id
from tables.services.knowledge_services.collection_management_service import (
    CollectionManagementService,
)
from tables.services.knowledge_services.storage_document_import_service import (
    SkipReason,
    max_storage_selection,
)

COLLECTION_DESCRIPTION_MAX_LENGTH = 2000


def validate_collection_description(value):
    """Clean SourceCollection.description and check its length.

    Appended to every knowledge tool description sent to the LLM, so the length
    is capped. Measured on the value as SourceCollection.save() cleans it.
    """
    cleaned = clean_collection_description(value)
    if len(cleaned) > COLLECTION_DESCRIPTION_MAX_LENGTH:
        raise serializers.ValidationError(
            f"Description must be {COLLECTION_DESCRIPTION_MAX_LENGTH} characters or less."
        )
    return cleaned


class RagConfigurationSummarySerializer(serializers.Serializer):
    """
    Serializer for RAG configuration summary.
    Used for displaying RAG implementations available for a collection.

    This is a non-model serializer since it aggregates data from multiple models.
    """

    rag_id = serializers.IntegerField(
        allow_null=True,
        help_text="ID of the specific RAG implementation (e.g., NaiveRag.naive_rag_id)",
    )
    rag_type = serializers.ChoiceField(
        choices=["naive", "graph"], help_text="Type of RAG implementation"
    )
    status = serializers.CharField(help_text="Current processing status of the RAG")
    is_ready_for_indexing = serializers.BooleanField(
        help_text="Whether this RAG configuration is ready to be indexed"
    )
    embedder_name = serializers.CharField(
        allow_null=True, required=False, help_text="Name of the embedder model"
    )
    embedder_id = serializers.IntegerField(
        allow_null=True, required=False, help_text="ID of the embedder configuration"
    )
    document_configs_count = serializers.IntegerField(
        required=False, help_text="Number of document configurations"
    )
    chunks_count = serializers.IntegerField(
        required=False, help_text="Total number of chunks generated"
    )
    embeddings_count = serializers.IntegerField(
        required=False, help_text="Total number of embeddings created"
    )
    indexing_document_config_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        help_text="IDs of document configs included in the current/last indexing run",
    )
    processing_document_ids = serializers.ListField(
        child=serializers.IntegerField(),
        required=False,
        help_text="IDs of documents in the current/last graph rag indexing run",
    )
    message = serializers.CharField(
        required=False,
        allow_null=True,
        help_text="Additional message (e.g., error or status info)",
    )
    outdated_reasons = serializers.DictField(
        child=serializers.CharField(),
        required=False,
        allow_null=True,
        help_text="Outdated reasons for this RAG configuration.",
    )
    indexing_usage = serializers.DictField(
        required=False,
        help_text="Token usage and cost of the last indexing run and the total across runs.",
    )
    processed_at = serializers.DateTimeField(
        allow_null=True,
        required=False,
        help_text="When the last successful indexing run finished; null if never successfully indexed.",
    )
    created_at = serializers.DateTimeField(help_text="When this RAG configuration was created")
    updated_at = serializers.DateTimeField(help_text="When this RAG configuration was last updated")


class RagConfigurationBriefSerializer(serializers.Serializer):
    """
    Compact RAG configuration summary nested inside a SourceCollection.
    """

    rag_id = serializers.IntegerField(
        allow_null=True,
        help_text="ID of the specific RAG implementation (e.g., NaiveRag.naive_rag_id)",
    )
    rag_type = serializers.ChoiceField(
        choices=["naive", "graph"], help_text="Type of RAG implementation"
    )
    status = serializers.CharField(help_text="Current processing status of the RAG")


class BaseRagTypeSerializer(serializers.ModelSerializer):
    """Serializer for BaseRagType."""

    class Meta:
        model = BaseRagType
        fields = [
            "rag_type_id",
            "rag_type",
            "source_collection",
        ]
        read_only_fields = fields


class DocumentMetadataSerializer(serializers.ModelSerializer):
    """
    Serializer for DocumentMetadata.
    Used for displaying uploaded document information.
    """

    class Meta:
        model = DocumentMetadata
        fields = [
            "document_id",
            "file_name",
            "file_type",
            "file_size",
            "source_collection",
        ]
        read_only_fields = fields


class DocumentListSerializer(serializers.ModelSerializer):
    """
    Lightweight serializer for listing documents in a collection.
    """

    class Meta:
        model = DocumentMetadata
        fields = [
            "document_id",
            "file_name",
            "file_type",
            "file_size",
        ]
        read_only_fields = fields


class DocumentUploadSerializer(serializers.Serializer):
    """
    Serializer for uploading documents to a collection.
    Handles multiple file uploads (drag & drop support).
    """

    files = serializers.ListField(
        child=serializers.FileField(),
        allow_empty=False,
        write_only=True,
        help_text="List of files to upload (supports multiple files)",
    )

    def validate_files(self, value):
        """
        Basic validation - just ensure files list is not empty.
        Detailed validation is done in DocumentManagementService.
        """
        if not value:
            raise serializers.ValidationError("At least one file must be provided.")
        return value


class SourceCollectionBulkDeleteSerializer(serializers.Serializer):
    collection_ids = BulkIdListField(help_text="IDs of the collections to delete")


class DocumentBulkDeleteSerializer(serializers.Serializer):
    """
    Serializer for bulk deletion of documents.
    Accepts list of document IDs to delete.
    """

    document_ids = serializers.ListField(
        child=serializers.IntegerField(),
        allow_empty=False,
        help_text="List of document IDs to delete",
    )

    def validate_document_ids(self, value):
        """
        Validate document IDs list.
        """
        if not value:
            raise serializers.ValidationError("At least one document ID must be provided.")

        # Remove duplicates
        unique_ids = list(set(value))

        return unique_ids


class CopyDocumentsSerializer(serializers.Serializer):
    """
    Serializer for copying documents into a target collection.
    """

    collection_id = serializers.IntegerField(
        min_value=1, help_text="ID of the target collection to copy documents into"
    )
    document_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        help_text="List of document IDs to copy",
    )

    def validate_document_ids(self, value):
        return list(dict.fromkeys(value))


class ImportFromStorageSerializer(serializers.Serializer):
    """Input for importing storage files into a collection."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Built per instance: the cap derives from settings, which a class
        # attribute would freeze at import time.
        self.fields["storage_file_ids"] = serializers.ListField(
            child=serializers.IntegerField(min_value=1),
            allow_empty=False,
            max_length=max_storage_selection(),
            help_text="Ids of storage files and/or folders; folders import every file beneath them",
        )

    def validate_storage_file_ids(self, value):
        return list(dict.fromkeys(value))


class ImportFromStorageSkippedSerializer(serializers.Serializer):
    """Response shape of one storage file left out of an import (schema only)."""

    storage_file_id = serializers.IntegerField()
    path = serializers.CharField()
    reason = serializers.ChoiceField(choices=[reason.value for reason in SkipReason])


class ImportFromStorageResponseSerializer(serializers.Serializer):
    """Response shape of a storage import (schema only)."""

    message = serializers.CharField()
    documents = DocumentMetadataSerializer(many=True)
    skipped = ImportFromStorageSkippedSerializer(many=True)


class SharedCollectionSerializer(serializers.Serializer):
    # Null for a collection the reader cannot View; its name stays.
    collection_id = serializers.IntegerField(allow_null=True)
    collection_name = serializers.CharField()


class DocumentDetailSerializer(serializers.ModelSerializer):
    """
    Detailed serializer for single document view.

    `content_hash` is the version an edit sends back, as nodes do;
    `shared_with_collections` lists the other collections whose documents use the same
    file, so the editor can ask whether an edit reaches them; a collection the reader
    cannot View is listed by name with a null id. Rendered for a person only with the
    request in the context; without it every id is shown.
    """

    collection_name = serializers.CharField(
        source="source_collection.collection_name", read_only=True
    )
    content_hash = serializers.CharField(
        source="document_content.content_hash", read_only=True, allow_null=True
    )
    shared_with_collections = serializers.SerializerMethodField()

    class Meta:
        model = DocumentMetadata
        fields = [
            "document_id",
            "file_name",
            "file_type",
            "file_size",
            "source_collection",
            "collection_name",
            "content_hash",
            "shared_with_collections",
        ]
        read_only_fields = fields

    @extend_schema_field(SharedCollectionSerializer(many=True))
    def get_shared_with_collections(self, document: DocumentMetadata) -> list[dict]:
        if document.document_content_id is None:
            return []
        # Through the managers of live rows: a copy in the recycle bin, alone or with its
        # collection, is not changed by an edit, so the user is not asked about it.
        live_copies = DocumentMetadata.objects.filter(
            source_collection=OuterRef("pk"),
            document_content_id=document.document_content_id,
        )
        collections = list(
            SourceCollection.objects.filter(
                Exists(live_copies), org_id=document.source_collection.org_id
            )
            .exclude(collection_id=document.source_collection_id)
            .order_by("collection_name")
        )
        return [
            {
                "collection_id": _shown_id(
                    self,
                    kind_for("knowledge_source"),
                    collection.collection_id,
                    lambda: (shared.collection_id for shared in collections),
                ),
                "collection_name": collection.collection_name,
            }
            for collection in collections
        ]


class DocumentTextSerializer(DocumentDetailSerializer):
    """A text document with its current text, for the editor; `content_hash` is that text's hash."""

    text = serializers.CharField(read_only=True)

    class Meta(DocumentDetailSerializer.Meta):
        fields = [*DocumentDetailSerializer.Meta.fields, "text"]
        read_only_fields = fields


class DocumentContentUpdateSerializer(serializers.Serializer):
    """The new text of a document, sent as a file so its size is bound by the upload limit."""

    file = serializers.FileField(allow_empty_file=True)
    scope = serializers.ChoiceField(
        choices=DocumentContentScope.choices, default=DocumentContentScope.THIS_COLLECTION
    )
    # The version the editor opened, as nodes send theirs; a different current one is a conflict.
    content_hash = serializers.RegexField(r"^[0-9a-f]{64}$")


class SourceCollectionListSerializer(
    EntityActionsAllowedSerializerMixin, LastEditFieldsSerializerMixin, serializers.ModelSerializer
):
    """
    Serializer for listing collections.
    Shows basic collection info plus a compact view of available RAG
    configurations (``rag_id``/``rag_type``/``status``). The full RAG summary is
    served by the retrieve endpoint.
    """

    document_count = serializers.IntegerField(
        read_only=True,
    )
    rag_configurations = serializers.SerializerMethodField(
        help_text="Compact list of RAG configurations (rag_id, rag_type, status)"
    )

    class Meta:
        model = SourceCollection
        fields = [
            "collection_id",
            "collection_name",
            "description",
            "created_by",
            "status",
            "document_count",
            "rag_configurations",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_rag_configurations(self, obj):
        """Compact RAG configs (rag_id/rag_type/status) for the collection list.

        Read for every collection the serializer renders at once (a list's child
        serves every row): NaiveRag and GraphRag one query each, naive ones first;
        the rag_type comes from the BaseRagType discriminator column. Returns ``[]``
        on error so a failed read never breaks the list.
        """
        if self._rag_configurations_by_collection is None:
            rendered = (
                self.parent.instance
                if isinstance(self.parent, serializers.ListSerializer)
                else [obj]
            )
            self._rag_configurations_by_collection = _rag_briefs_by_collection(
                [collection.pk for collection in rendered]
            )
        return self._rag_configurations_by_collection.get(obj.pk, [])

    _rag_configurations_by_collection: dict[int, list] | None = None


def _rag_briefs_by_collection(collection_ids: list[int]) -> dict[int, list]:
    """Return the compact RAG configs of each collection; {} when they cannot be read."""

    def briefs(model, id_field: str):
        return model.objects.filter(base_rag_type__source_collection__in=collection_ids).values(
            collection=F("base_rag_type__source_collection_id"),
            rag_id=F(id_field),
            rag_type=F("base_rag_type__rag_type"),
            status=F("rag_status"),
        )

    try:
        by_collection = defaultdict(list)
        for brief in itertools.chain(
            briefs(NaiveRag, "naive_rag_id"), briefs(GraphRag, "graph_rag_id")
        ):
            by_collection[brief.pop("collection")].append(brief)
    except DatabaseError as error:
        logger.error(
            "Error fetching RAG configurations for collections {}: {}", collection_ids, error
        )
        return {}
    return {
        collection_id: RagConfigurationBriefSerializer(rag_configs, many=True).data
        for collection_id, rag_configs in by_collection.items()
    }


class SourceCollectionDetailSerializer(
    EntityActionsAllowedSerializerMixin, LastEditFieldsSerializerMixin, serializers.ModelSerializer
):
    """
    Serializer for retrieving a single collection with all details.
    Includes RAG configurations to show what RAG types are available.
    """

    document_count = serializers.IntegerField(source="documents.count", read_only=True)
    rag_configurations = serializers.SerializerMethodField(
        help_text="List of RAG configurations for this collection (NaiveRag, GraphRag, etc.)"
    )

    class Meta:
        model = SourceCollection
        fields = [
            "collection_id",
            "collection_name",
            "description",
            "created_by",
            "status",
            "document_count",
            "rag_configurations",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields

    def get_rag_configurations(self, obj):
        """
        Get all RAG configurations for this collection.
        Business logic is delegated to CollectionManagementService.
        """

        try:
            naive_rags = (
                NaiveRag.objects.filter(base_rag_type__source_collection=obj)
                .select_related("embedder")
                .annotate(**CollectionManagementService.naive_rag_count_annotations())
            )
            graph_rags = (
                GraphRag.objects.filter(base_rag_type__source_collection=obj)
                .select_related("embedder", "llm")
                .annotate(documents_count=Count("graph_rag_documents"))
            )
            rag_configs = [
                *(CollectionManagementService._get_naive_rag_summary(r) for r in naive_rags),
                *(CollectionManagementService._get_graph_rag_summary(r) for r in graph_rags),
            ]
            return RagConfigurationSummarySerializer(rag_configs, many=True).data
        except Exception as e:
            logger.error(
                f"Error fetching RAG configurations for collection {obj.collection_id}: {e}"
            )
            return []


class SourceCollectionCreateSerializer(AuthorSummarySerializerMixin, serializers.ModelSerializer):
    """
    Serializer for creating a new empty collection.
    """

    class Meta:
        model = SourceCollection
        fields = [
            "collection_id",
            "collection_name",
            "description",
            "created_by",
            "status",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "collection_id",
            "created_by",
            "status",
            "created_at",
            "updated_at",
        ]
        extra_kwargs = {
            "collection_name": {"required": False, "allow_blank": True},
            "description": {"required": False, "allow_blank": True},
        }
        validators = []

    def validate_collection_name(self, value):
        if value and len(value) > 255:
            raise serializers.ValidationError("Collection name must be 255 characters or less.")
        return value

    def validate_description(self, value):
        return validate_collection_description(value)


class SourceCollectionUpdateSerializer(serializers.ModelSerializer):
    """
    Serializer for updating collection.
    Only allows updating collection_name.
    """

    class Meta:
        model = SourceCollection
        fields = ["collection_name", "description"]
        extra_kwargs = {
            "description": {"required": False, "allow_blank": True},
        }

    def validate_collection_name(self, value):
        if not value or not value.strip():
            raise serializers.ValidationError("Collection name cannot be empty.")
        if len(value) > 255:
            raise serializers.ValidationError("Collection name must be 255 characters or less.")
        return value

    def validate_description(self, value):
        return validate_collection_description(value)


class UpdateSourceCollectionSerializer(serializers.ModelSerializer):
    """
    Serializer for updating only specific fields of a SourceCollection.
    """

    class Meta:
        model = SourceCollection
        fields = ["collection_name", "description"]
        validators = []

    def validate_description(self, value):
        return validate_collection_description(value)


class CopySourceCollectionSerializer(serializers.Serializer):
    new_collection_name = serializers.CharField(required=False)


class RagInputSerializer(serializers.Serializer):
    """
    Input serializer for rag field in Agent create/update.
    """

    rag_type = serializers.ChoiceField(
        choices=["naive", "graph"], help_text="Type of RAG implementation"
    )
    rag_id = serializers.IntegerField(min_value=1, help_text="ID of the RAG instance")


class NestedSearchConfigSerializer(serializers.Serializer):
    """
    Nested search config serializer
    Handles multiple RAG types: {"naive": {...}, "graph": {...}}

    Uses get_fields() for lazy imports to avoid circular dependencies
    """

    def get_fields(self):
        from tables.serializers.graph_rag_serializers import (
            GraphSearchConfigInputSerializer,
        )
        from tables.serializers.naive_rag_serializers import (
            NaiveSearchConfigInputSerializer,
        )

        fields = super().get_fields()
        fields["naive"] = NaiveSearchConfigInputSerializer(
            required=False, help_text="Naive RAG search config"
        )
        fields["graph"] = GraphSearchConfigInputSerializer(
            required=False, help_text="Graph RAG search config"
        )
        return fields

    def validate(self, attrs):
        """Ensure at least one RAG type is provided."""
        if not attrs:
            raise serializers.ValidationError(
                "At least one RAG type must be provided (e.g., 'naive', 'graph')"
            )
        return attrs
