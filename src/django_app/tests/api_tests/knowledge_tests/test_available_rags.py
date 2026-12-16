"""GET /source-collections/{id}/available-rags/ — the RAGs a collection offers to
agents and nodes, filtered by status (default: completed and new)."""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.knowledge_models import NaiveRag

pytestmark = pytest.mark.django_db


def _available_rags(auth_client, collection, query=None):
    url = reverse("sourcecollection-available-rags", args=[collection.collection_id])
    response = auth_client.get(url, query or {})
    assert response.status_code == status.HTTP_200_OK
    return response.json()


def test_lists_the_fields_a_client_reads(auth_client, source_collection, naive_rag):
    naive_rag.rag_status = NaiveRag.NaiveRagStatus.COMPLETED
    naive_rag.save()

    [rag] = _available_rags(auth_client, source_collection)

    assert rag["rag_id"] == naive_rag.naive_rag_id
    assert rag["rag_type"] == "naive"
    assert rag["rag_status"] == "completed"
    assert rag["collection_id"] == source_collection.collection_id


@pytest.mark.parametrize(
    "rag_status, query, listed",
    [
        ("new", None, True),
        ("processing", None, False),
        ("processing", {"status": "processing"}, True),
        ("completed", {"status": "processing"}, False),
    ],
)
def test_status_filter(auth_client, source_collection, naive_rag, rag_status, query, listed):
    naive_rag.rag_status = rag_status
    naive_rag.save()

    rags = _available_rags(auth_client, source_collection, query)

    assert [rag["rag_id"] for rag in rags] == ([naive_rag.naive_rag_id] if listed else [])
