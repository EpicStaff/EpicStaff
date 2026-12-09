"""Another org's references to an embedding config are not usage of it."""

import pytest

from ai_models.models import EmbeddingConfig
from ai_models.services.delete_services.embedding_config_delete_service import (
    EmbeddingConfigDeleteService,
)
from rbac.access.effective import EffectivePermissions
from rbac.models import Organization
from rbac.models.enums import Permission, ResourceType
from tables.models.knowledge_models.collection_models import (
    BaseRagType,
    SourceCollection,
)
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag


@pytest.mark.django_db
def test_another_orgs_references_are_not_usage():
    """Each RAG source lives in org B and points at org A's config; neither may reach
    org A's preview or block its delete."""
    org_a = Organization.objects.create(name="Org A")
    org_b = Organization.objects.create(name="Org B")
    config = EmbeddingConfig.objects.create(org=org_a, custom_name="cfg")
    for rag_model, rag_kind in (
        (GraphRag, BaseRagType.RagType.GRAPH),
        (NaiveRag, BaseRagType.RagType.NAIVE),
    ):
        collection = SourceCollection.objects.create(
            org=org_b, collection_name=f"foreign-{rag_kind}"
        )
        rag_type = BaseRagType.objects.create(
            source_collection=collection, rag_type=rag_kind
        )
        rag_model.objects.create(base_rag_type=rag_type, embedder=config)

    can_read_sources = EffectivePermissions(
        is_superadmin=False,
        role=None,
        by_resource={ResourceType.KNOWLEDGE_SOURCES.value: int(Permission.READ)},
    )
    preview = EmbeddingConfigDeleteService(
        org_id=org_a.id, effective=can_read_sources, user=None
    ).preview([config.id])
    assert [
        (bucket.resource_type, bucket.total_count)
        for bucket in preview.usage[config.id].buckets
    ] == [(ResourceType.KNOWLEDGE_SOURCES.value, 0)]

    # A caller who can read nothing would be blocked by any usage it cannot see.
    can_read_nothing = EffectivePermissions(is_superadmin=False, role=None, by_resource={})
    result = EmbeddingConfigDeleteService(
        org_id=org_a.id, effective=can_read_nothing, user=None
    ).delete([config.id])
    assert result.deleted_ids == [config.id]
    assert not EmbeddingConfig.objects.filter(id=config.id).exists()
