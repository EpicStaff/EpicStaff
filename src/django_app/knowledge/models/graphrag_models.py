from django.contrib.postgres.fields import ArrayField
from django.db import models
from django.db.models import PositiveIntegerField
from tables.models.base_models import SoftDeleteFields, soft_delete_consistency_constraint

from knowledge.models.collection_models import BaseRagType, DocumentMetadata


class GraphRag(SoftDeleteFields, models.Model):
    class Slot(models.TextChoices):
        A = "a"
        B = "b"

    class GraphRagStatus(models.TextChoices):
        """
        - NEW - new rag
        - PROCESSING - rag is in indexing
        - COMPLETED - rag is indexed
        - FAILED - rag failed at indexing
        - OUTDATED - rag completed, but outdated by changes of indexing config, embedding config
        or document content.
        """

        NEW = "new"
        PROCESSING = "processing"
        COMPLETED = "completed"
        FAILED = "failed"
        CANCELLED = "cancelled"
        OUTDATED = "outdated"

    graph_rag_id = models.AutoField(primary_key=True)
    base_rag_type = models.ForeignKey(
        BaseRagType,
        on_delete=models.CASCADE,
        related_name="graph_rags",
        limit_choices_to={"rag_type": BaseRagType.RagType.GRAPH},
    )
    embedder = models.ForeignKey(
        "ai_models.EmbeddingConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    llm = models.ForeignKey(
        "ai_models.LLMConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    index_config = models.OneToOneField(
        "GraphRagIndexConfig",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="graph_rag",
        help_text="Index configuration for this GraphRag",
    )

    rag_status = models.CharField(
        max_length=20,
        choices=GraphRagStatus.choices,
        default=GraphRagStatus.NEW,
    )
    outdated_reasons = models.JSONField(default=dict, blank=True)
    error_message = models.TextField(null=True, blank=True)
    indexing_usage = models.JSONField(
        default=dict,
        db_default={},
        blank=True,
        editable=False,
        help_text="Token usage and cost of indexing runs, written by the knowledge service.",
    )

    indexing_document_config_ids = ArrayField(
        base_field=PositiveIntegerField(),
        default=list,
        blank=True,
    )
    slot = models.CharField(max_length=1, choices=Slot.choices, default=Slot.A)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = "graph_rag"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(name="tables_graphrag_soft_delete_consistency")
        ]

    def add_outdated_reason(self, code: str, detail: str):
        self.outdated_reasons.setdefault(code, detail)

    def clear_outdated_reason(self):
        self.outdated_reasons.clear()

    def update_rag_status(self: "GraphRag"):
        """Update status based on document states."""
        document_statuses = set(
            self.graph_rag_documents.values_list("status", flat=True).distinct()
        )

        if GraphRagDocument.Status.OUTDATED in document_statuses or self.outdated_reasons:
            new_status = self.GraphRagStatus.OUTDATED
        elif self.indexing_document_config_ids:
            new_status = self.GraphRagStatus.PROCESSING
        elif GraphRagDocument.Status.COMPLETED in document_statuses:
            new_status = self.GraphRagStatus.COMPLETED
        elif GraphRagDocument.Status.FAILED in document_statuses:
            new_status = self.GraphRagStatus.FAILED
        else:
            new_status = self.GraphRagStatus.NEW

        if self.rag_status != new_status:
            self.rag_status = new_status
            return True
        return False


class GraphRagDocument(SoftDeleteFields, models.Model):
    """
    Link table connecting GraphRag to specific documents.

    Purpose:
    - GraphRag can include a subset of documents from the collection
    - Allows adding/removing documents from GraphRag independently
    """

    class Status(models.TextChoices):
        """
        - NEW - new document link
        - COMPLETED - document is indexed
        - FAILED - document failed at indexing
        - OUTDATED - document is outdated, but outdated by changes of indexing config, embedding
        config or document content.
        """

        NEW = "new"
        COMPLETED = "completed"
        FAILED = "failed"
        OUTDATED = "outdated"

    graph_rag_document_id = models.AutoField(primary_key=True)
    graph_rag = models.ForeignKey(
        GraphRag,
        on_delete=models.CASCADE,
        related_name="graph_rag_documents",
    )
    document = models.ForeignKey(
        DocumentMetadata,
        on_delete=models.CASCADE,
        related_name="graph_rag_links",
    )
    status = models.CharField(
        default=Status.NEW,
        choices=Status.choices,
        max_length=20,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    indexed_content_hash = models.CharField(
        max_length=64,
        null=True,
        blank=True,
        help_text=(
            "SHA-256 of the document content the last successful graph build read; knowledge "
            "writes it. An edit that brings the content back to it undoes the outdating."
        ),
    )

    class Meta:
        db_table = "graph_rag_document"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(
                name="tables_graphragdocument_soft_delete_consistency"
            ),
            models.UniqueConstraint(
                fields=["graph_rag", "document"],
                name="unique_graph_rag_document",
            ),
        ]

    def __str__(self):
        return f"GraphRagDocument({self.graph_rag_id}, {self.document_id})"


class GraphRagInputFileType(models.TextChoices):
    CSV = "csv", "CSV"
    TEXT = "text", "Text"
    JSON = "json", "JSON"


class GraphRagChunkStrategyType(models.TextChoices):
    TOKENS = "tokens", "Tokens"
    SENTENCE = "sentence", "Sentence"


class GraphRagIndexConfig(models.Model):
    """
    Unified index configuration for GraphRAG.
    Contains all settings for input, chunking, entity extraction, and clustering.
    """

    def default_entity_types():
        """Default entity extraction types."""
        return ["organization", "person", "geo", "event"]

    # --- Input Configuration ---
    file_type = models.CharField(
        max_length=10,
        choices=GraphRagInputFileType.choices,
        default=GraphRagInputFileType.TEXT,
        help_text="Input file type to use (csv, text, json).",
    )

    # --- Chunking Configuration ---
    chunk_size = models.PositiveIntegerField(
        default=1200,
        help_text="The chunk size to use.",
    )
    chunk_overlap = models.PositiveIntegerField(
        default=100,
        help_text="The chunk overlap to use.",
    )
    chunk_strategy = models.CharField(
        max_length=20,
        choices=GraphRagChunkStrategyType.choices,
        default=GraphRagChunkStrategyType.TOKENS,
        help_text="The chunking strategy to use (tokens or sentence).",
    )

    # --- Entity Extraction Configuration ---
    entity_types = models.JSONField(
        default=default_entity_types,
        help_text=(
            "The entity extraction types to use. "
            "Defaults to ['organization', 'person', 'geo', 'event']"
        ),
    )
    max_gleanings = models.PositiveIntegerField(
        default=1,
        help_text="The maximum number of entity gleanings to use.",
    )

    # --- Cluster Graph Configuration ---
    max_cluster_size = models.PositiveIntegerField(
        default=10,
        help_text="The maximum cluster size to use.",
    )

    class Meta:
        db_table = "graph_rag_index_config"

    def __str__(self):
        return (
            f"GraphRagIndexConfig(chunk_size={self.chunk_size}, "
            f"entity_types={len(self.entity_types)}, "
            f"max_cluster_size={self.max_cluster_size})"
        )
