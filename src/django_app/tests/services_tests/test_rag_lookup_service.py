"""RagLookupService resolves the RAG of many collections in one query.

Which RAG wins is pinned through the payload a flow run gets (test_task_node_payload.py);
the query count is only visible here. Session start looks up every surface collection of
the flow and its subflows at once, so a query per collection or per RAG would grow with them.
"""

import pytest

from tables.models.knowledge_models.collection_models import BaseRagType, SourceCollection
from tables.models.knowledge_models.graphrag_models import GraphRag
from tables.models.knowledge_models.naive_rag_models import NaiveRag
from tables.services.rag_lookup_service import RagLookupService
from tests.knowledge_index import index_graph_rag, index_naive_rag
from tests.rbac_cross_org_fixtures import acme  # noqa: F401


def _collections_with_rags(org, model, rag_type, index) -> list[SourceCollection]:
    """Three collections, each with an indexed RAG and one without an index."""
    collections = []
    for number in range(3):
        collection = SourceCollection.objects.create(org=org, collection_name=f"Lookup {number}")
        for indexed in (True, False):
            base_rag_type = BaseRagType.objects.create(
                source_collection=collection, rag_type=rag_type
            )
            rag = model.objects.create(base_rag_type=base_rag_type, rag_status="failed")
            if indexed:
                index(rag)
        collections.append(collection)
    return collections


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("model", "rag_type", "index", "id_field"),
    [
        (NaiveRag, BaseRagType.RagType.NAIVE, index_naive_rag, "naive_rag_id"),
        (GraphRag, BaseRagType.RagType.GRAPH, index_graph_rag, "graph_rag_id"),
    ],
    ids=["naive", "graph"],
)
def test_lookup_of_many_collections_is_one_query(
    acme, django_assert_num_queries, model, rag_type, index, id_field
):
    collections = _collections_with_rags(acme, model, rag_type, index)

    with django_assert_num_queries(1):
        lookup = RagLookupService.lookup_rags(
            model, [collection.pk for collection in collections], id_field
        )

    assert set(lookup.searchable) == {collection.pk for collection in collections}
