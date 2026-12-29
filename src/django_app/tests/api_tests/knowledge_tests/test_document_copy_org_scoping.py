"""Document copy, download and bulk delete never cross an organization boundary.

A copy or download names its documents and target collection in the request body or query,
so another organization's row is refused as a 400 on that field, worded like a missing one.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from knowledge.models import DocumentMetadata, SourceCollection
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.knowledge_content import stored_document_content


def _document(collection, **fields) -> DocumentMetadata:
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(b"text"),
        file_name="notes.txt",
        file_type="txt",
        file_size=4,
        **fields,
    )


@pytest.fixture
def own_collection(acme):
    return SourceCollection.objects.create(collection_name="Own collection", org=acme)


@pytest.fixture
def foreign_collection(beta):
    return SourceCollection.objects.create(collection_name="Foreign collection", org=beta)


def _copy(client, collection, documents):
    return client.post(
        reverse("document-copy"),
        {
            "collection_id": collection.collection_id,
            "document_ids": [document.document_id for document in documents],
        },
        format="json",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("target", "document_sources", "refused"),
    [
        ("foreign", ["own"], ("collection_not_found", "collection_id")),
        ("own", ["foreign"], ("documents_not_found", "document_ids")),
        ("own", ["source", "foreign"], ("documents_not_found", "document_ids")),
    ],
    ids=["into-foreign-collection", "of-foreign-document", "mixing-own-and-foreign"],
)
def test_copy_across_orgs_is_refused_on_its_field_and_copies_nothing(
    acme_admin_client, acme, own_collection, foreign_collection, target, document_sources, refused
):
    collections = {
        "own": own_collection,
        "foreign": foreign_collection,
        "source": SourceCollection.objects.create(collection_name="Source", org=acme),
    }
    documents = [_document(collections[source]) for source in document_sources]
    before = DocumentMetadata.objects.count()

    response = _copy(acme_admin_client, collections[target], documents)

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert [(item["code"], item["attr"]) for item in response.json()["errors"]] == [refused]
    assert DocumentMetadata.objects.count() == before


@pytest.mark.django_db
def test_copy_within_the_active_org_succeeds(acme_admin_client, acme, own_collection):
    source = SourceCollection.objects.create(collection_name="Source", org=acme)

    response = _copy(acme_admin_client, own_collection, [_document(source)])

    assert response.status_code == status.HTTP_201_CREATED, response.content
    assert own_collection.documents.count() == 1


def _download(client, documents):
    return client.get(
        reverse("document-download"),
        {"document_ids": ",".join(str(document.document_id) for document in documents)},
    )


@pytest.mark.django_db
def test_download_mixing_own_and_foreign_documents_is_400(
    acme_admin_client, own_collection, foreign_collection
):
    response = _download(acme_admin_client, [_document(own_collection), _document(foreign_collection)])

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.django_db
def test_download_answers_a_foreign_document_like_a_missing_one(acme_admin_client, foreign_collection):
    foreign_document = _document(foreign_collection)
    missing_id = foreign_document.document_id + 1000

    foreign_response = _download(acme_admin_client, [foreign_document])
    missing_response = acme_admin_client.get(reverse("document-download"), {"document_ids": str(missing_id)})

    assert foreign_response.status_code == missing_response.status_code == status.HTTP_400_BAD_REQUEST
    # Only the id the caller sent differs; nothing tells a foreign document from a missing one.
    assert foreign_response.json()["errors"][0]["detail"].replace(
        str(foreign_document.document_id), "<id>"
    ) == missing_response.json()["errors"][0]["detail"].replace(str(missing_id), "<id>")


@pytest.mark.django_db
@pytest.mark.parametrize("document_count", [1, 2], ids=["single-file", "archive"])
def test_download_of_own_documents_succeeds(acme_admin_client, own_collection, document_count):
    documents = [_document(own_collection) for _ in range(document_count)]

    response = _download(acme_admin_client, documents)

    assert response.status_code == status.HTTP_200_OK


@pytest.mark.django_db
@pytest.mark.parametrize("foreign", [True, False], ids=["foreign-document", "missing-document"])
def test_bulk_delete_answers_a_foreign_document_like_a_missing_one(acme_admin_client, foreign_collection, foreign):
    document_id = _document(foreign_collection).document_id if foreign else 987654321

    response = acme_admin_client.post(
        reverse("document-bulk-delete"), {"document_ids": [document_id]}, format="json"
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data["deleted_documents"] == []
    assert DocumentMetadata.objects.filter(pk=document_id).exists() is foreign
