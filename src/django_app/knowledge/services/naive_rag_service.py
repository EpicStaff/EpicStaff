from typing import Any

from ai_models.models import EmbeddingConfig
from django.db import models, transaction
from django.db.models import Count, OuterRef, Q, QuerySet, Subquery
from django.db.models.functions import Coalesce
from loguru import logger
from rest_framework.exceptions import ValidationError
from src.shared.models import UserAction
from src.shared.models.knowledge_new import ChunkingConfig
from user_audit.recorder import record_user_action

from knowledge.constants import (
    DOCUMENT_CONTENT_CHANGED_REASON,
    FILE_TYPE_SPECIFIC_STRATEGIES,
    MAX_CHUNK_OVERLAP,
    MAX_CHUNK_REGEX_LENGTH,
    MAX_CHUNK_SIZE,
    MAX_HEADERS_LEVEL,
    MAX_ROWS_IN_CHUNK,
    MIN_CHUNK_OVERLAP,
    MIN_CHUNK_SIZE,
    MIN_HEADERS_LEVEL,
    MIN_ROWS_IN_CHUNK,
    UNIVERSAL_STRATEGIES,
)
from knowledge.exceptions import (
    CollectionNotFoundException,
    DocumentConfigNotFoundException,
    EmbedderNotFoundException,
    InvalidChunkParametersException,
    NaiveRagNotFoundException,
)
from knowledge.models import (
    BaseRagType,
    DocumentMetadata,
    NaiveRag,
    NaiveRagChunk,
    NaiveRagDocumentConfig,
    NaiveRagEmbedding,
    NaiveRagPreviewChunk,
    SourceCollection,
)
from knowledge.services.chunking_rules import chunk_size_and_overlap_errors
from knowledge.services.collection_last_edit import (
    record_collection_edits,
    record_rag_change,
)
from knowledge.services.embedding_change_service import EmbeddingChangeService

# The fields of a document config that decide how its document is chunked.
CHUNKING_SETTING_FIELDS = ("chunk_strategy", "chunk_size", "chunk_overlap", "additional_params")


def _field_reasons(error: InvalidChunkParametersException) -> list[dict[str, Any]]:
    """List a config's chunking problems as `{field, reason}`, the shape a bulk update reports."""
    if not isinstance(error.detail, dict):
        return [{"field": None, "reason": str(error.detail)}]
    return [
        {"field": field, "reason": str(message)}
        for field, messages in error.detail.items()
        for message in messages
    ]


class NaiveRagService:
    """
    Service for NaiveRag operations.

    Handles:
    - Creating/updating NaiveRag configuration
    - Managing per-document configurations
    - Bulk operations
    """

    @staticmethod
    def get_allowed_strategies_for_file_type(file_type: str) -> set:
        specific = FILE_TYPE_SPECIFIC_STRATEGIES.get(file_type, set())
        return UNIVERSAL_STRATEGIES | specific

    @staticmethod
    def is_strategy_allowed_for_file_type(strategy: str, file_type: str) -> bool:
        allowed = NaiveRagService.get_allowed_strategies_for_file_type(file_type)
        return strategy in allowed

    @staticmethod
    def validate_strategy_for_file_type(
        chunk_strategy: str, file_type: str, file_name: str
    ) -> None:
        """
        Validate that chunk strategy is allowed for the file type.

        Business Rules:
        - token, character: Allowed for ALL file types
        - json: Only for JSON files
        - markdown: Only for MD files
        - html: Only for HTML files
        - csv: Only for CSV files
        """
        if not NaiveRagService.is_strategy_allowed_for_file_type(chunk_strategy, file_type):
            allowed = NaiveRagService.get_allowed_strategies_for_file_type(file_type)
            raise InvalidChunkParametersException(
                f"Strategy '{chunk_strategy}' is not allowed for file type '{file_type}'. "
                f"File '{file_name}' can only use strategies: {', '.join(sorted(allowed))}"
            )

    @staticmethod
    def get_collection(collection_id: int) -> SourceCollection:
        """Get collection by ID."""
        try:
            return SourceCollection.objects.get(collection_id=collection_id)
        except SourceCollection.DoesNotExist as e:
            raise CollectionNotFoundException(collection_id) from e

    @staticmethod
    def get_embedder(embedder_id: int, *, kept_id: int | None = None) -> EmbeddingConfig:
        """Get embedder by ID. One in the recycle bin is found only when it is `kept_id`,
        the embedder the RAG already has."""
        try:
            return EmbeddingConfig.all_objects.get(Q(active=True) | Q(pk=kept_id), pk=embedder_id)
        except EmbeddingConfig.DoesNotExist as e:
            raise EmbedderNotFoundException(embedder_id) from e

    @staticmethod
    def get_naive_rag(naive_rag_id: int) -> NaiveRag:
        """Get NaiveRag by ID."""
        try:
            return NaiveRag.objects.select_related(
                "base_rag_type", "base_rag_type__source_collection", "embedder"
            ).get(naive_rag_id=naive_rag_id)
        except NaiveRag.DoesNotExist as e:
            raise NaiveRagNotFoundException(naive_rag_id) from e

    @staticmethod
    def get_or_none_naive_rag_by_collection(collection_id: int) -> NaiveRag | None:
        """
        Get NaiveRag for a collection, or None if doesn't exist.
        """
        try:
            base_rag = BaseRagType.objects.get(
                source_collection_id=collection_id, rag_type=BaseRagType.RagType.NAIVE
            )
            return NaiveRag.objects.select_related("embedder").get(base_rag_type=base_rag)
        except (BaseRagType.DoesNotExist, NaiveRag.DoesNotExist):
            return None

    @classmethod
    def _create_rag(
        cls,
        collection: SourceCollection,
        embedding_config: EmbeddingConfig,
    ) -> NaiveRag:
        base_rag_type = BaseRagType.objects.create(
            source_collection=collection, rag_type=BaseRagType.RagType.NAIVE
        )

        rag = NaiveRag.objects.create(
            base_rag_type=base_rag_type,
            embedder=embedding_config,
            rag_status=NaiveRag.NaiveRagStatus.NEW,
        )

        logger.info(
            "Created NaiveRag {} for collection {}",
            rag.naive_rag_id,
            collection.collection_id,
        )

        return rag

    @classmethod
    def _update_rag(
        cls,
        rag: NaiveRag,
        collection: SourceCollection,
        embedding_config: EmbeddingConfig,
    ) -> NaiveRag:
        if rag.embedder_id != embedding_config.pk:
            rag = EmbeddingChangeService.switch_embedder(rag, embedding_config)

        logger.info(
            "Updated NaiveRag {} for collection {}",
            rag.naive_rag_id,
            collection.collection_id,
        )

        return rag

    @classmethod
    @transaction.atomic
    def create_or_update_naive_rag(
        cls, collection_id: int, embedder_id: int, *, user: object | None = None
    ) -> NaiveRag:
        """
        Create new NaiveRag or update existing one.
        Creates BaseRagType + NaiveRag in one transaction.

        Records a created RAG as a `created` user action under its collection, and an
        embedder change as the collection `updated`; an unchanged RAG records nothing.

        Args:
            collection_id: ID of source collection
            embedder_id: ID of embedder to use. One in the recycle bin counts as missing,
                unless the RAG already uses it.
            user: Acting user, recorded as the collection's last editor when the RAG is
                created or its embedder changes

        Returns:
            NaiveRag instance (new or updated)
        """
        collection = cls.get_collection(collection_id)
        rag = cls.get_or_none_naive_rag_by_collection(collection_id)
        embedder = cls.get_embedder(embedder_id, kept_id=rag.embedder_id if rag else None)

        if rag is not None:
            embedder_before = rag.embedder_id
            rag = cls._update_rag(rag, collection, embedder)
            changed = rag.embedder_id != embedder_before
            record_rag_change(collection, changed=changed)
        else:
            rag = cls._create_rag(collection, embedder)
            changed = True
            record_user_action(
                action=UserAction.CREATED, org_id=collection.org_id, target=rag, parent=collection
            )
        if changed:
            record_collection_edits([collection_id], user)

        return rag

    @staticmethod
    def validate_additional_params(additional_params: Any) -> None:
        """Check the per-strategy chunker parameters inside `additional_params`.

        The `csv` and `character` sub-objects are checked whenever present, whichever
        strategy is selected, because stored params can carry keys of other strategies.
        Absent keys are allowed: the chunkers apply their own defaults.

        Raises:
            InvalidChunkParametersException: Its detail names each invalid parameter by its
                dotted path (`additional_params.csv.rows_in_chunk`).
        """
        errors: dict[str, list[str]] = {}

        def add_error(field: str, reason: str) -> None:
            errors.setdefault(f"additional_params.{field}", []).append(reason)

        def is_integer(value: Any) -> bool:
            return isinstance(value, int) and not isinstance(value, bool)

        if not isinstance(additional_params, dict):
            raise InvalidChunkParametersException(
                {"additional_params": ["'additional_params' must be an object"]}
            )

        if "csv" in additional_params:
            csv_params = additional_params["csv"]
            if not isinstance(csv_params, dict):
                add_error("csv", "'csv' must be an object")
            else:
                if "rows_in_chunk" in csv_params:
                    rows_in_chunk = csv_params["rows_in_chunk"]
                    if not is_integer(rows_in_chunk) or not (
                        MIN_ROWS_IN_CHUNK <= rows_in_chunk <= MAX_ROWS_IN_CHUNK
                    ):
                        add_error(
                            "csv.rows_in_chunk",
                            f"'rows_in_chunk' must be an integer between {MIN_ROWS_IN_CHUNK}"
                            f" and {MAX_ROWS_IN_CHUNK}",
                        )
                if "headers_level" in csv_params:
                    headers_level = csv_params["headers_level"]
                    if not is_integer(headers_level) or not (
                        MIN_HEADERS_LEVEL <= headers_level <= MAX_HEADERS_LEVEL
                    ):
                        add_error(
                            "csv.headers_level",
                            f"'headers_level' must be an integer between {MIN_HEADERS_LEVEL}"
                            f" and {MAX_HEADERS_LEVEL}",
                        )

        if "character" in additional_params:
            character_params = additional_params["character"]
            if not isinstance(character_params, dict):
                add_error("character", "'character' must be an object")
            else:
                regex = character_params.get("regex")
                if regex is not None and not isinstance(regex, str):
                    add_error("character.regex", "'regex' must be a string")
                elif regex is not None and len(regex) > MAX_CHUNK_REGEX_LENGTH:
                    add_error(
                        "character.regex",
                        f"'regex' must be at most {MAX_CHUNK_REGEX_LENGTH} characters long",
                    )

        if errors:
            raise InvalidChunkParametersException(errors)

    @classmethod
    def validate_chunking_settings(
        cls,
        *,
        chunk_strategy: str,
        chunk_size: int,
        chunk_overlap: int,
        additional_params: Any,
        file_type: str,
    ) -> None:
        """Check one document's complete chunking settings against every chunking rule.

        The single rule set for naive document configs: the config update, bulk update,
        index estimate, chunk preview and collection import all call it with the values
        that would be stored, so none of them can accept what another refuses.

        Args:
            chunk_strategy: Must be allowed for `file_type`.
            chunk_size: Within MIN_CHUNK_SIZE..MAX_CHUNK_SIZE.
            chunk_overlap: Within MIN_CHUNK_OVERLAP..MAX_CHUNK_OVERLAP and at most
                `chunking_rules.max_chunk_overlap(chunk_size)`.
            additional_params: Checked by `validate_additional_params`.
            file_type: The document's file type.

        Raises:
            InvalidChunkParametersException: Its detail lists each broken rule under the
                field it concerns.
        """
        errors = chunk_size_and_overlap_errors(
            chunk_size,
            chunk_overlap,
            size_bounds=(MIN_CHUNK_SIZE, MAX_CHUNK_SIZE),
            overlap_bounds=(MIN_CHUNK_OVERLAP, MAX_CHUNK_OVERLAP),
        )

        if not cls.is_strategy_allowed_for_file_type(chunk_strategy, file_type):
            allowed = cls.get_allowed_strategies_for_file_type(file_type)
            reason = (
                f"chunk_strategy '{chunk_strategy}' is not valid"
                f" for file type '{file_type}'. Allowed: {', '.join(sorted(allowed))}"
            )
            errors["chunk_strategy"] = [reason]

        try:
            cls.validate_additional_params(additional_params)
        except InvalidChunkParametersException as error:
            # Its fields are all under `additional_params`, so none collides with the above.
            errors.update(error.detail)

        if errors:
            raise InvalidChunkParametersException(errors)

    @classmethod
    def _update_document_config(
        cls,
        config: NaiveRagDocumentConfig,
        data: dict[str, Any],
        *,
        commit: bool = True,
    ) -> tuple[NaiveRagDocumentConfig, set[str]]:
        # A field sent as None is not changed, so the stored value is the one to check.
        merged = {
            field: getattr(config, field) if data.get(field) is None else data[field]
            for field in CHUNKING_SETTING_FIELDS
        }
        cls.validate_chunking_settings(**merged, file_type=config.document.file_type)

        updated_fields = set()
        for field, value in data.items():
            old_value = getattr(config, field)
            if value is not None and old_value != value:
                updated_fields.add(field)
                setattr(config, field, value)

        if updated_fields:
            if config.status == NaiveRagDocumentConfig.NaiveRagDocumentStatus.COMPLETED:
                config.status = NaiveRagDocumentConfig.NaiveRagDocumentStatus.OUTDATED
                config.add_outdated_reason(
                    code="document_config_changed",
                    detail="Document config was changed.",
                )
                updated_fields.update(["status", "outdated_reasons"])
            if commit:
                config.save(update_fields=updated_fields)

        return config, updated_fields

    @classmethod
    @transaction.atomic
    def update_document_config(
        cls,
        config_id: int,
        naive_rag_id: int,
        data: dict[str, Any],
        *,
        user: object | None = None,
    ) -> NaiveRagDocumentConfig:
        """
        Update existing document config.
        Only updates provided fields.

        Args:
            config_id: ID of config to update
            naive_rag_id: ID of NaiveRag (for validation)
            data: Data to update document config.
            user: Acting user, recorded as the collection's last editor if a field changed

        Returns:
            Updated config

        Raises:
            DocumentConfigNotFoundException: If config not found or doesn't belong to naive_rag
        """
        try:
            rag = cls.get_naive_rag(naive_rag_id)
            config = (
                NaiveRagDocumentConfig.objects
                .select_related("document", "naive_rag")
                .get(naive_rag_document_id=config_id, naive_rag_id=naive_rag_id)
            )  # fmt: off

        except NaiveRagDocumentConfig.DoesNotExist as e:
            raise DocumentConfigNotFoundException(config_id=config_id) from e

        config, updated_fields = cls._update_document_config(config, data)
        rag_updated_fields = set()
        if "status" in updated_fields:
            rag.add_outdated_reason("document_config_changed", "Document config was changed.")
            rag_updated_fields.add("outdated_reasons")
        if rag.update_rag_status():
            rag_updated_fields.add("rag_status")
        if rag_updated_fields:
            rag.save(update_fields=rag_updated_fields)
        if updated_fields:
            record_collection_edits([rag.base_rag_type.source_collection_id], user)
        return config

    @staticmethod
    def get_document_configs_for_naive_rag(
        naive_rag_id: int,
    ) -> QuerySet[NaiveRagDocumentConfig]:
        """
        Get the document configs of a NaiveRag as an unevaluated queryset, to be paged.

        Args:
            naive_rag_id: ID of NaiveRag

        Returns:
            Configs by file name, with ``chunks_count`` and ``embeddings_count`` annotated
        """
        # Verify NaiveRag exists
        NaiveRagService.get_naive_rag(naive_rag_id)

        # Subqueries, because joining both relations would multiply their rows.
        def count_per_config(model: type[models.Model]) -> Coalesce:
            per_config = (
                model.objects.filter(naive_rag_document_config=OuterRef("pk"))
                .order_by()
                .values("naive_rag_document_config")
                .annotate(count=Count("pk"))
                .values("count")
            )
            return Coalesce(Subquery(per_config), 0)

        return (
            NaiveRagDocumentConfig.objects.filter(naive_rag_id=naive_rag_id)
            .select_related("document")
            .annotate(
                chunks_count=count_per_config(NaiveRagChunk),
                embeddings_count=count_per_config(NaiveRagEmbedding),
            )
            .order_by("document__file_name", "naive_rag_document_id")
        )

    @staticmethod
    @transaction.atomic
    def delete_naive_rag(naive_rag_id: int, *, user: object | None = None) -> dict[str, Any]:
        """
        Delete NaiveRag and its BaseRagType.
        Cascades to document configs.

        Args:
            naive_rag_id: ID of NaiveRag to delete
            user: Acting user, recorded as the collection's last editor

        Returns:
            dict with deletion info
        """
        naive_rag = NaiveRagService.get_naive_rag(naive_rag_id)
        base_rag_type = naive_rag.base_rag_type
        collection_id = base_rag_type.source_collection_id

        # Count configs before deletion
        config_count = NaiveRagDocumentConfig.objects.filter(naive_rag=naive_rag).count()

        # Delete (cascades to configs)
        base_rag_type.delete()  # This will cascade to NaiveRag and configs

        logger.info(
            f"Deleted NaiveRag {naive_rag_id} for collection {collection_id} "
            f"with {config_count} document configs"
        )
        record_collection_edits([collection_id], user)

        return {
            "naive_rag_id": naive_rag_id,
            "collection_id": collection_id,
            "deleted_config_count": config_count,
        }

    @staticmethod
    @transaction.atomic
    def init_document_configs(
        naive_rag_id: int, *, user: object | None = None
    ) -> list[NaiveRagDocumentConfig]:
        """
        Initialize document configs with defaults for documents that don't have configs yet.

        Business Logic:
        - Get all documents in the collection (via NaiveRag)
        - Get document IDs that already have configs
        - Create configs with DEFAULT values only for NEW documents (without configs)
        - Existing configs remain unchanged

        Args:
            naive_rag_id: ID of NaiveRag
            user: Acting user, recorded as the collection's last editor if a config is created

        Returns:
            List of newly created configs (empty list if all docs already configured)
        """
        from knowledge.constants import (
            DEFAULT_CHUNK_OVERLAP,
            DEFAULT_CHUNK_SIZE,
            DEFAULT_CHUNK_STRATEGY,
        )

        # Get NaiveRag and verify it exists
        naive_rag = NaiveRagService.get_naive_rag(naive_rag_id)
        collection_id = naive_rag.base_rag_type.source_collection_id

        # Get all documents in collection
        all_documents = DocumentMetadata.objects.filter(source_collection_id=collection_id)

        if not all_documents.exists():
            logger.info(
                f"No documents found in collection {collection_id} for NaiveRag {naive_rag_id}"
            )
            return []

        # Get document IDs that already have configs
        existing_config_doc_ids = set(
            NaiveRagDocumentConfig.objects.filter(naive_rag=naive_rag).values_list(
                "document_id", flat=True
            )
        )

        # Filter documents that need new configs
        documents_without_configs = all_documents.exclude(document_id__in=existing_config_doc_ids)

        if not documents_without_configs.exists():
            logger.info(f"All documents already configured for NaiveRag {naive_rag_id}")
            return []

        # Create configs with defaults for new documents
        new_configs = []
        for document in documents_without_configs:
            # Validate strategy for file type
            if not NaiveRagService.is_strategy_allowed_for_file_type(
                DEFAULT_CHUNK_STRATEGY, document.file_type
            ):
                # Skip documents incompatible with default strategy
                logger.warning(
                    f"Skipping document {document.document_id} ({document.file_type}): "
                    f"incompatible with default strategy '{DEFAULT_CHUNK_STRATEGY}'"
                )
                continue

            config = NaiveRagDocumentConfig.objects.create(
                naive_rag=naive_rag,
                document=document,
                chunk_size=DEFAULT_CHUNK_SIZE,
                chunk_overlap=DEFAULT_CHUNK_OVERLAP,
                chunk_strategy=DEFAULT_CHUNK_STRATEGY,
                additional_params={},
                status=NaiveRagDocumentConfig.NaiveRagDocumentStatus.NEW,
            )
            new_configs.append(config)

        logger.info(
            f"Initialized {len(new_configs)} new document configs for NaiveRag {naive_rag_id}. "
            f"Existing configs unchanged: {len(existing_config_doc_ids)}"
        )
        if new_configs:
            record_collection_edits([collection_id], user)

        return new_configs

    @classmethod
    @transaction.atomic
    def bulk_update_document_configs_with_partial_errors(
        cls,
        naive_rag_id: int,
        data: list[dict[str, Any]],
        *,
        user: object | None = None,
    ) -> dict[str, Any]:
        """
        Bulk update multiple document configs with partial success support.
        Updates valid configs and collects errors for invalid ones.

        Args:
            naive_rag_id: ID of NaiveRag (for validation)
            data: Data to update document config.
            user: Acting user, recorded as the collection's last editor if a config changed;
                the collection is recorded as updated then (see `record_rag_change`)

        Returns:
            Dict with:
                - updated_count: Number of successfully updated configs
                - failed_count: Number of failed configs
                - configs: List of all configs with their current DB values
                - config_errors: Dict mapping config_id to list of error dicts

        Raises:
            ValidationError: An item's config is missing or belongs to another RAG; the
                detail names each such item as `<position>.id`. Nothing is saved.
        """
        rag = cls.get_naive_rag(naive_rag_id)

        config_ids = {i["id"] for i in data}
        config_query = (
            NaiveRagDocumentConfig.objects
            .filter(naive_rag_id=naive_rag_id, naive_rag_document_id__in=config_ids)
            .select_related("document")
        )  # fmt: off
        config_map = {c.naive_rag_document_id: c for c in config_query}
        missing_ids = config_ids - set(config_map.keys())
        if missing_ids:
            # The body is a list of configs, so each refusal is named by the item's
            # position and its `id` field.
            raise ValidationError(
                {
                    str(index): {
                        "id": [
                            (
                                f"Config {item['id']} not found or doesn't belong to"
                                f" NaiveRag {naive_rag_id}."
                            )
                        ]
                    }
                    for index, item in enumerate(data)
                    if item["id"] in missing_ids
                },
                code=DocumentConfigNotFoundException.default_code,
            )

        errors = {}
        total_updated_fields = set()
        total_updated_configs = []
        total_unupdated_configs = []
        total_failed_configs = []
        for updated_data in data:
            config = config_map[updated_data.pop("id")]
            try:
                config, updated_fields = cls._update_document_config(
                    config, updated_data, commit=False
                )
                if updated_fields:
                    total_updated_fields.update(updated_fields)
                    total_updated_configs.append(config)
                else:
                    total_unupdated_configs.append(config)

            except InvalidChunkParametersException as e:
                errors[config.naive_rag_document_id] = _field_reasons(e)
                total_failed_configs.append(config)

        if total_updated_configs:
            NaiveRagDocumentConfig.objects.bulk_update(
                total_updated_configs,
                fields=total_updated_fields,
                batch_size=100,
            )
            rag_updated_fields = set()
            if "status" in total_updated_fields:
                rag.add_outdated_reason("document_config_changed", "Document config was changed.")
                rag_updated_fields.add("outdated_reasons")
            if rag.update_rag_status():
                rag_updated_fields.add("rag_status")
            if rag_updated_fields:
                rag.save(update_fields=rag_updated_fields)
            record_collection_edits([rag.base_rag_type.source_collection_id], user)
        record_rag_change(rag.base_rag_type.source_collection, changed=bool(total_updated_configs))

        updated = len(total_updated_configs)
        unupdated = len(total_unupdated_configs)
        failed = len(total_failed_configs)

        logger.info(
            "Bulk update completed: Updated={}, Unupdated={}, Failed={}",
            updated,
            unupdated,
            failed,
        )

        return {
            "updated": updated,
            "unupdated": unupdated,
            "failed": failed,
            "configs": total_updated_configs + total_unupdated_configs + total_failed_configs,
            "errors": errors,
        }

    @classmethod
    def resolve_effective_document_configs(
        cls, naive_rag_id: int, overrides: list[dict[str, Any]]
    ) -> dict[int, ChunkingConfig]:
        """Merge unsaved chunking settings into the stored configs without saving anything.

        Applies the same rules as the bulk update (`validate_chunking_settings`) to the
        stored values merged with the overrides.

        Args:
            naive_rag_id: NaiveRag the configs must belong to. The caller has already
                checked that it is in the active organization.
            overrides: Items validated by `DocumentConfigEstimateOverrideSerializer`.

        Returns:
            Effective chunking settings by document config id, in the shape knowledge_new
            expects. Nothing is saved.

        Raises:
            ValidationError: A config is missing or belongs to another RAG.
            InvalidChunkParametersException: A merged config breaks a chunking rule; the
                detail nests each config's problems under its position in `overrides`.
        """
        config_ids = {item["document_config_id"] for item in overrides}
        configs = {
            config.naive_rag_document_id: config
            for config in NaiveRagDocumentConfig.objects.filter(
                naive_rag_id=naive_rag_id, naive_rag_document_id__in=config_ids
            ).select_related("document")
        }
        missing_ids = config_ids - set(configs)
        if missing_ids:
            raise ValidationError(
                f"Configs not found or don't belong to"
                f" NaiveRag {naive_rag_id}: {sorted(missing_ids)}",
                code=DocumentConfigNotFoundException.default_code,
            )

        errors: dict[str, Any] = {}
        for index, item in enumerate(overrides):
            config_id = item["document_config_id"]
            fields = {key: value for key, value in item.items() if key != "document_config_id"}
            try:
                cls._update_document_config(configs[config_id], fields, commit=False)
            except InvalidChunkParametersException as error:
                errors[str(index)] = error.detail
        if errors:
            raise InvalidChunkParametersException(errors)

        return {
            config_id: ChunkingConfig(
                chunk_strategy=config.chunk_strategy,
                chunk_size=config.chunk_size,
                chunk_overlap=config.chunk_overlap,
                extra=config.additional_params or {},
            )
            for config_id, config in configs.items()
        }

    @staticmethod
    def mark_documents_content_changed(document_ids: list[int]) -> None:
        """Outdate the indexed configs of documents whose content changed, and drop their previews.

        A config whose document holds again the content it was indexed from is no longer
        outdated by the change, and is up to date again when nothing else outdated it.
        Configs never indexed keep their status: the next run indexes them anyway. The
        previews go for every config of these documents, because the indexer reuses a
        stored preview while the chunking settings are unchanged and would embed the
        old text.
        """
        configs = NaiveRagDocumentConfig.objects.filter(document_id__in=document_ids)
        NaiveRagPreviewChunk.objects.filter(naive_rag_document_config__in=configs).delete()

        code, detail = DOCUMENT_CONTENT_CHANGED_REASON
        status = NaiveRagDocumentConfig.NaiveRagDocumentStatus
        affected_rag_ids = set()
        for config in configs.filter(status__in=[status.COMPLETED, status.OUTDATED]).select_related(
            "document__document_content"
        ):
            if _holds_indexed_content(config.document, config.indexed_content_hash):
                if code not in config.outdated_reasons:
                    continue
                config.outdated_reasons.pop(code)
                if not config.outdated_reasons:
                    config.status = status.COMPLETED
            else:
                config.status = status.OUTDATED
                config.add_outdated_reason(code, detail)
            config.save(update_fields=["status", "outdated_reasons"])
            affected_rag_ids.add(config.naive_rag_id)

        for rag in NaiveRag.objects.filter(naive_rag_id__in=affected_rag_ids):
            still_changed = any(
                code in reasons
                for reasons in rag.naive_rag_configs.values_list("outdated_reasons", flat=True)
            )
            if still_changed:
                rag.add_outdated_reason(code, detail)
            else:
                rag.outdated_reasons.pop(code, None)
            rag.update_rag_status()
            rag.save(update_fields=["outdated_reasons", "rag_status"])

    @staticmethod
    def lock_rags_of_documents(document_ids: list[int]) -> None:
        """Lock the naive RAGs that index these documents until the transaction ends.

        knowledge_new claims a run's documents under the same row lock, so once this
        returns a run has either recorded its documents in `indexing_document_config_ids`
        or waits for this transaction to finish.
        """
        rag_ids = NaiveRagDocumentConfig.objects.filter(document_id__in=document_ids).values(
            "naive_rag_id"
        )
        list(
            NaiveRag.objects.select_for_update()
            .filter(pk__in=rag_ids)
            .order_by("pk")
            .values_list("pk", flat=True)
        )

    @staticmethod
    def indexing_collection_names(document_ids: list[int]) -> set[str]:
        """Return the names of the collections whose naive RAG is indexing one of these documents now.

        A document counts from the moment a run takes it, not only while it is being
        processed: the run reads each file later, one by one.
        """
        configs = NaiveRagDocumentConfig.objects.filter(
            document_id__in=document_ids
        ).select_related("naive_rag__base_rag_type__source_collection")
        return {
            config.naive_rag.base_rag_type.source_collection.collection_name
            for config in configs
            if config.status == NaiveRagDocumentConfig.NaiveRagDocumentStatus.PROCESSING
            or config.naive_rag_document_id in config.naive_rag.indexing_document_config_ids
        }

    @staticmethod
    def sync_rag_status_after_config_removal(rag: NaiveRag) -> None:
        updated_fields = set()
        has_outdated = (
            rag.naive_rag_configs
            .filter(status=NaiveRagDocumentConfig.NaiveRagDocumentStatus.OUTDATED)
            .exists()
        )  # fmt: off
        if not has_outdated and rag.outdated_reasons:
            rag.clear_outdated_reason()
            updated_fields.add("outdated_reasons")
        if rag.update_rag_status():
            updated_fields.add("rag_status")
        if updated_fields:
            rag.save(update_fields=updated_fields)

    @staticmethod
    @transaction.atomic
    def bulk_delete_document_configs(
        naive_rag_id: int, config_ids: list[int], *, user: object | None = None
    ) -> dict[str, Any]:
        """
        Bulk delete multiple document configs by their config IDs.

        Args:
            naive_rag_id: ID of NaiveRag (for validation)
            config_ids: List of config IDs to delete
            user: Acting user, recorded as the collection's last editor if a config was deleted;
                the collection is recorded as updated then (see `record_rag_change`)

        Returns:
            dict with deletion info

        Raises:
            InvalidChunkParametersException: If config_ids list is empty
            DocumentConfigNotFoundException: If any config not found or doesn't belong to naive_rag
        """
        if not config_ids:
            raise InvalidChunkParametersException("config_ids list cannot be empty")

        rag = NaiveRagService.get_naive_rag(naive_rag_id)

        configs = NaiveRagDocumentConfig.objects.filter(
            naive_rag_id=naive_rag_id,
            naive_rag_document_id__in=config_ids,
        )
        found_ids = list(configs.values_list("naive_rag_document_id", flat=True))
        missing_ids = set(config_ids) - set(found_ids)
        if missing_ids:
            logger.warning(
                "Configs not found or don't belong to NaiveRag {}: {}",
                naive_rag_id,
                sorted(missing_ids),
            )

        configs.delete()
        NaiveRagService.sync_rag_status_after_config_removal(rag)
        if found_ids:
            record_collection_edits([rag.base_rag_type.source_collection_id], user)
        record_rag_change(rag.base_rag_type.source_collection, changed=bool(found_ids))
        deleted = len(found_ids)
        logger.info(f"Bulk deleted {deleted} document configs: {found_ids}")

        return {
            "deleted_count": deleted,
            "deleted_config_ids": sorted(found_ids),
        }

    @staticmethod
    @transaction.atomic
    def delete_document_config(
        config_id: int, naive_rag_id: int, *, user: object | None = None
    ) -> dict[str, Any]:
        """
        Delete a single document config.

        Args:
            config_id: ID of config to delete
            naive_rag_id: ID of NaiveRag (for validation)
            user: Acting user, recorded as the collection's last editor

        Returns:
            dict with deletion info

        Raises:
            DocumentConfigNotFoundException: If config not found or doesn't belong to naive_rag
        """
        try:
            config = NaiveRagDocumentConfig.objects.get(
                naive_rag_document_id=config_id,
            )
        except NaiveRagDocumentConfig.DoesNotExist as e:
            raise DocumentConfigNotFoundException(config_id=config_id) from e

        # Validate config belongs to the specified naive_rag
        if config.naive_rag_id != naive_rag_id:
            raise DocumentConfigNotFoundException(
                f"Config {config_id} does not belong to NaiveRag {naive_rag_id}"
            )

        rag = config.naive_rag
        document_name = config.document.file_name
        config.delete()
        NaiveRagService.sync_rag_status_after_config_removal(rag)
        record_collection_edits([rag.base_rag_type.source_collection_id], user)

        logger.info(f"Deleted document config {config_id} for document '{document_name}'")

        return {
            "config_id": config_id,
            "document_name": document_name,
        }

    @staticmethod
    def search_chunks(
        naive_rag_id: int,
        document_config_id: int,
        query: str,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """
        Search preview chunks of a document config by text query.

        Returns preview chunks whose text contains the query as a
        case-insensitive substring (internal whitespace preserved).

        Returns:
            {
                "total_matches": int,
                "preview_chunk_ids": List[int],
            }

        Raises:
            DocumentConfigNotFoundException: if config does not exist or does
                not belong to the given naive_rag.
        """

        config_exists = NaiveRagDocumentConfig.objects.filter(
            naive_rag_document_id=document_config_id,
            naive_rag_id=naive_rag_id,
        ).exists()
        if not config_exists:
            raise DocumentConfigNotFoundException(
                f"DocumentConfig {document_config_id} not found for NaiveRag {naive_rag_id}"
            )

        if not query:
            return {
                "total_matches": 0,
                "preview_chunk_ids": [],
            }

        preview_qs = (
            NaiveRagPreviewChunk.objects.filter(naive_rag_document_config_id=document_config_id)
            .filter(text__icontains=query)
            .order_by("chunk_index")
        )

        preview_total = preview_qs.count()
        preview_chunk_ids = list(
            preview_qs.values_list("preview_chunk_id", flat=True)[offset : offset + limit]
        )

        return {
            "total_matches": preview_total,
            "preview_chunk_ids": preview_chunk_ids,
        }

    @staticmethod
    def get_preview_chunks_by_ids(
        naive_rag_id: int,
        document_config_id: int,
        preview_chunk_ids: list[int],
    ) -> list[NaiveRagPreviewChunk]:
        """
        Return preview chunks of a document config by a list of preview_chunk_ids.

        - Validates that the config belongs to the given naive_rag.
        - Deduplicates the input ids while preserving first-occurrence order.
        - Filters chunks scoped to the config (rejects ids belonging to other
          configs / naive_rag instances).
        - Returns chunks in the same order as the deduplicated input ids.
          Missing or foreign ids are silently skipped.

        Raises:
            DocumentConfigNotFoundException: if config does not exist or does
                not belong to the given naive_rag.
        """
        config_exists = NaiveRagDocumentConfig.objects.filter(
            naive_rag_document_id=document_config_id,
            naive_rag_id=naive_rag_id,
        ).exists()
        if not config_exists:
            raise DocumentConfigNotFoundException(
                f"DocumentConfig {document_config_id} not found for NaiveRag {naive_rag_id}"
            )

        unique_ids = list(dict.fromkeys(preview_chunk_ids))
        if not unique_ids:
            return []

        chunks = NaiveRagPreviewChunk.objects.filter(
            naive_rag_document_config_id=document_config_id,
            preview_chunk_id__in=unique_ids,
        )
        chunks_by_id = {c.preview_chunk_id: c for c in chunks}

        return [chunks_by_id[i] for i in unique_ids if i in chunks_by_id]


def _holds_indexed_content(document, indexed_content_hash: str | None) -> bool:
    """Whether `document` holds the content an index recorded it was built from."""
    content = document.document_content
    return (
        indexed_content_hash is not None
        and content is not None
        and content.content_hash == indexed_content_hash
    )
