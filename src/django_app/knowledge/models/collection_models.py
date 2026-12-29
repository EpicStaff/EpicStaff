import ntpath
import re

from django.core.exceptions import SuspiciousFileOperation
from django.db import models
from loguru import logger
from rbac.models.last_edit import LastEditTrackedModel
from rbac.models.org_scoped import OrgScopedModel
from tables.models.base_models import (
    ActiveManager,
    SoftDeleteFields,
    SoftDeleteMixin,
    soft_delete_consistency_constraint,
)
from utils.naming import truncate_for_suffix

from knowledge.enums import DocumentFileType, RagType

# The room a collection name keeps for its " (N)" deduplication suffix: N up to 9999.
WIDEST_NUMBER_SUFFIX = " (9999)"

_WHITESPACE_CONTROL_CHARS_RE = re.compile(r"[\n\t]")
_C0_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def clean_collection_description(description: str) -> str:
    """Turn newlines and tabs into spaces, drop other C0 control chars, trim.

    Not capped like tool descriptions: the 2000-character limit is checked on input.
    """
    return _C0_CONTROL_CHARS_RE.sub("", _WHITESPACE_CONTROL_CHARS_RE.sub(" ", description)).strip()


def is_bare_file_name(file_name: str) -> bool:
    """
    True when file_name is a plain file name carrying no path component.

    Anything that could steer a directory join away from its target folder is
    not a name we accept: directory separators (both flavours, since the
    consumer may run on either platform), a Windows drive prefix, and the
    current/parent directory entries.
    """
    if file_name in (".", ".."):
        return False
    if ntpath.splitdrive(file_name)[0]:
        return False
    return "/" not in file_name and "\\" not in file_name


class SourceCollection(OrgScopedModel, LastEditTrackedModel, SoftDeleteMixin, models.Model):
    objects = ActiveManager()
    all_objects = models.Manager()

    class SourceCollectionStatus(models.TextChoices):
        """
        Status of SourceCollection
        """

        EMPTY = "empty"
        UPLOADING = "uploading"
        COMPLETED = "completed"

    class SourceCollectionOrigin(models.TextChoices):
        """
        Origin of SourceCollection
        """

        USER = "user"
        NODE = "node"
        TOOL = "tool"

    collection_id = models.AutoField(primary_key=True)
    collection_name = models.CharField(max_length=255, blank=True)
    description = models.TextField(
        blank=True,
        default="",
        help_text=(
            "LLM-facing context describing this collection's contents. Appended to "
            "the description of every knowledge tool generated for this collection "
            "so agents know when to use it. Blank means no extra context is added."
        ),
    )
    collection_origin = models.CharField(
        max_length=20,
        choices=SourceCollectionOrigin.choices,
        default=SourceCollectionOrigin.USER,
    )

    status = models.CharField(
        max_length=20,
        choices=SourceCollectionStatus.choices,
        default=SourceCollectionStatus.EMPTY,
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta(OrgScopedModel.Meta):
        db_table = "tables_sourcecollection"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(
                name="tables_sourcecollection_soft_delete_consistency"
            ),
            models.UniqueConstraint(
                fields=["org", "collection_name"],
                condition=models.Q(active=True),
                name="unique_collection_name_per_org",
            ),
        ]

    def __str__(self):
        return self.collection_name

    def _generate_unique_collection_name(self, base_name):
        """Return `base_name`, or the first free "<base_name> (N)" when it is taken.

        The base is cut so the numbered name still fits the column, and a cut never
        ends in a space. Taken names are looked up by the base cut for the widest
        suffix (WIDEST_NUMBER_SUFFIX), a prefix every candidate up to N = 9999 shares.
        """
        max_length = self._meta.get_field("collection_name").max_length
        # rstrip like each candidate's base below, or a run of spaces at the cut point
        # leaves candidates outside the prefix and a taken one counts as free.
        lookup_prefix = truncate_for_suffix(base_name, WIDEST_NUMBER_SUFFIX, max_length).rstrip()
        existing_names = set(
            SourceCollection.objects.filter(
                org_id=self.org_id, collection_name__startswith=lookup_prefix
            ).values_list("collection_name", flat=True)
        )

        if base_name not in existing_names:
            return base_name

        counter = 1
        while True:
            suffix = f" ({counter})"
            new_name = truncate_for_suffix(base_name, suffix, max_length).rstrip() + suffix
            if new_name not in existing_names:
                return new_name
            counter += 1

    def save(self, *args, **kwargs):
        base_name = self.collection_name or "Untitled Collection"

        if (
            not self.pk
            or self.__class__.objects.filter(pk=self.pk)
            .values_list("collection_name", flat=True)
            .first()
            != base_name
        ):
            self.collection_name = self._generate_unique_collection_name(base_name)

        self.description = clean_collection_description(self.description)
        super().save(*args, **kwargs)

    def update_collection_status(self):
        """Update collection status based on document statuses"""
        if not self.documents.exists():
            self.status = self.SourceCollectionStatus.EMPTY
        else:
            self.status = self.SourceCollectionStatus.COMPLETED
        self.save(update_fields=["status", "updated_at"])


class DocumentContent(models.Model):
    """The stored file behind a document and every copy of it.

    The bytes live in the knowledge bucket of object storage, read and written through
    `DocumentContentStorage`. Copies of a document point at the same row, so the file is
    deleted only once no document refers to the row any more.
    """

    object_key = models.CharField(
        max_length=512, unique=True, help_text="Key of the stored file in the knowledge bucket."
    )
    content_hash = models.CharField(
        max_length=64, help_text="SHA-256 of the stored file's bytes, as hex."
    )

    class Meta:
        db_table = "tables_documentcontent"

    def __str__(self):
        return f"Content {self.content_id}"


class DocumentMetadata(SoftDeleteFields):
    """
    Model to store file metadata records
    """

    DocumentFileType = DocumentFileType

    document_id = models.AutoField(primary_key=True)
    file_name = models.CharField(max_length=255, blank=True)
    file_type = models.CharField(max_length=10, choices=DocumentFileType.choices, blank=True)
    file_size = models.PositiveIntegerField(help_text="Size in bytes", null=True)

    source_collection = models.ForeignKey(
        SourceCollection,
        on_delete=models.CASCADE,
        related_name="documents",
        null=True,
    )
    document_content = models.ForeignKey(
        DocumentContent,
        on_delete=models.CASCADE,
        related_name="metadata_records",
        null=True,
    )

    class Meta:
        db_table = "tables_documentmetadata"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(
                name="tables_documentmetadata_soft_delete_consistency"
            )
        ]
        indexes = [models.Index(fields=["source_collection"])]

    def save(self, *args, **kwargs):
        if self.file_name and not is_bare_file_name(self.file_name):
            raise SuspiciousFileOperation(
                f"file_name {self.file_name!r} must be a plain file name, not a path"
            )

        res = super().save(*args, **kwargs)
        collection = self.source_collection
        if collection is None:
            logger.warning(f"Source collection for document {self.file_name} not found!")
        else:
            self.source_collection.update_collection_status()
        return res

    def delete(self, using=None, keep_parents=None):
        res = super().delete(using, keep_parents)
        if self.source_collection is None:
            logger.warning(f"Source collection for document {self.file_name} not found!")
        else:
            self.source_collection.update_collection_status()

        return res

    def __str__(self):
        return f"{self.file_name}"


class BaseRagType(SoftDeleteFields):
    """
    Purpose: Common interface for all RAG implementations

    Relationships:
    - Belongs to one SourceCollection
    - Subclassed by concrete rag types (NaiveRAG, GraphRAG, etc.)
    """

    RagType = RagType

    rag_type_id = models.AutoField(primary_key=True)
    rag_type = models.CharField(max_length=30, choices=RagType.choices)

    source_collection = models.ForeignKey(
        SourceCollection,
        on_delete=models.CASCADE,
        related_name="rag_types",
    )

    class Meta:
        abstract = False  # This is a concrete model for polymorphism
        db_table = "tables_baseragtype"
        default_manager_name = "objects"
        base_manager_name = "all_objects"
        constraints = [
            soft_delete_consistency_constraint(name="tables_baseragtype_soft_delete_consistency")
        ]

    def __str__(self):
        return f"{self.rag_type}"
