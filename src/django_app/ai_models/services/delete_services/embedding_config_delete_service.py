from rbac.models.enums import ResourceType
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.services.delete_services.base_delete_service import BaseDeleteService
from tables.services.delete_services.usage import (
    BucketCollector,
    UsageReport,
    build_reports,
)

from ai_models.models import EmbeddingConfig


class EmbeddingConfigDeleteService(BaseDeleteService):
    """Delete service for EmbeddingConfig entities.

    One bucket: the SourceCollections whose GraphRag or NaiveRag uses the
    config (KNOWLEDGE_SOURCES). A collection with both a GraphRag and a
    NaiveRag on the same embedder is one collection; BucketCollector folds the
    two rows.

    Deliberately not counted: the `DefaultModels.embedding_config` default
    and the global `DefaultCrewConfig.embedding_config` singleton field -- they have no
    ViewSet or resource type to check the caller's visibility against. Unlike the
    LLM defaults, nothing runs on the embedding default: a collection copies it into
    its own RAG config when created, so emptying the default takes no collection's
    embedder and there is nothing to list behind it.
    """

    model = EmbeddingConfig
    # Both RAG kinds reach their SourceCollection and embedder by the same paths.
    rag_models = (GraphRag, NaiveRag)

    def collect_usage(self, ids: list[int]) -> dict[int, UsageReport]:
        """Collections referencing each config."""
        collections = BucketCollector.for_resource(
            ResourceType.KNOWLEDGE_SOURCES, self._entity_permissions
        )

        if ids:
            for rag_model in self.rag_models:
                collections.add_rows(
                    rag_model.objects.filter(
                        base_rag_type__source_collection__org_id=self.org_id,
                        embedder_id__in=ids,
                    )
                    .values_list(
                        "embedder_id",
                        "base_rag_type__source_collection__collection_id",
                        "base_rag_type__source_collection__collection_name",
                    )
                    .distinct(),
                )

        return build_reports(ids, [collections])
