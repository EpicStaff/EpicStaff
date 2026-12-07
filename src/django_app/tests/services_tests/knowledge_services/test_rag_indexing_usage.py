"""The `indexing_usage` column the knowledge service writes is exposed read-only."""

import pytest

from tables.serializers.graph_rag_serializers import GraphRagSerializer
from tables.serializers.naive_rag_serializers import NaiveRagSerializer
from tables.services.knowledge_services.collection_management_service import (
    CollectionManagementService,
)

pytestmark = pytest.mark.django_db

USAGE = {
    "last_run": {
        "embedding_tokens": 120,
        "llm_input_tokens": None,
        "llm_output_tokens": None,
        "cost_usd": 0.0024,
        "completed_at": "2026-10-13T08:00:00Z",
    },
    "total": {
        "embedding_tokens": 340,
        "llm_input_tokens": None,
        "llm_output_tokens": None,
        "cost_usd": 0.0068,
    },
}


@pytest.mark.parametrize(
    ("serializer_class", "rag_fixture"),
    [(NaiveRagSerializer, "naive_rag"), (GraphRagSerializer, "graph_rag")],
    ids=["naive", "graph"],
)
def test_rag_serializer_exposes_stored_usage(request, serializer_class, rag_fixture):
    rag = request.getfixturevalue(rag_fixture)
    rag.indexing_usage = USAGE
    rag.save(update_fields=["indexing_usage"])

    assert serializer_class(rag).data["indexing_usage"] == USAGE


def test_client_cannot_write_usage(naive_rag):
    serializer = NaiveRagSerializer(naive_rag, data={"indexing_usage": USAGE}, partial=True)

    assert serializer.is_valid()
    assert "indexing_usage" not in serializer.validated_data


def test_collection_rag_summaries_carry_usage(source_collection, naive_rag, graph_rag):
    naive_rag.indexing_usage = USAGE
    naive_rag.save(update_fields=["indexing_usage"])

    summaries = CollectionManagementService.get_rag_configurations(
        source_collection.collection_id
    )

    by_type = {summary["rag_type"]: summary for summary in summaries}
    assert by_type["naive"]["indexing_usage"] == USAGE
    assert by_type["graph"]["indexing_usage"] == {}
