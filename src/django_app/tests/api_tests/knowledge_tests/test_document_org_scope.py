"""Document download, preview and copy: what they return or write, and the permission each needs.

Cross-organization 404s for download and copy live in test_document_copy_org_scoping.py.
"""

import pytest
from django.urls import reverse
from rest_framework import status

from knowledge.models import DocumentMetadata, SourceCollection
from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.knowledge_content import stored_document_content

ACME_CONTENT = b"acme document"


@pytest.fixture
def acme_admin_client(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


@pytest.fixture
def acme_member_client(client_as, member_only, acme):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _create_document(org, content, name):
    collection = SourceCollection.objects.create(collection_name=f"{name}-source", org=org)
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=stored_document_content(content),
        file_name=f"{name}.txt",
        file_type="txt",
        file_size=len(content),
    )


@pytest.fixture
def acme_document(acme):
    return _create_document(acme, ACME_CONTENT, "acme")


@pytest.fixture
def acme_target_collection(acme):
    return SourceCollection.objects.create(collection_name="acme-target", org=acme)


def _download(client, *documents):
    document_ids = ",".join(str(document.document_id) for document in documents)
    return client.get(reverse("document-download"), {"document_ids": document_ids})


def _copy(client, collection, *documents):
    return client.post(
        reverse("document-copy"),
        {
            "collection_id": collection.collection_id,
            "document_ids": [document.document_id for document in documents],
        },
        format="json",
    )


# ---- download ----------------------------------------------------------------


@pytest.mark.django_db
def test_download_own_document_returns_its_content(acme_admin_client, acme_document):
    response = _download(acme_admin_client, acme_document)

    assert response.status_code == status.HTTP_200_OK
    assert response.content == ACME_CONTENT


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("звіт", "attachment; filename*=utf-8''%D0%B7%D0%B2%D1%96%D1%82.txt"),
        ("annual\nreport", 'attachment; filename="annual_report.txt"'),
    ],
    ids=["non-latin", "newline"],
)
def test_download_serves_a_document_under_its_name(acme_admin_client, acme, name, expected):
    """A newline cannot be sent in a header, so it must not fail the download."""
    response = _download(acme_admin_client, _create_document(acme, ACME_CONTENT, name))

    assert response.status_code == status.HTTP_200_OK
    assert response.content == ACME_CONTENT
    assert response["Content-Disposition"] == expected


@pytest.mark.django_db
def test_download_of_a_document_whose_file_is_gone_is_404(
    acme_admin_client, acme_document, knowledge_bucket
):
    knowledge_bucket.files.pop(acme_document.document_content.object_key)

    response = _download(acme_admin_client, acme_document)

    assert response.status_code == status.HTTP_404_NOT_FOUND
    assert error_codes(response.json()) == ["document_content_missing"]


@pytest.mark.django_db
def test_a_reader_without_export_previews_but_cannot_download(acme_member_client, acme_document):
    """Preview needs only READ by design; taking the file away (download, bulk ZIP) needs EXPORT."""
    preview = acme_member_client.get(
        reverse("document-preview", kwargs={"pk": acme_document.document_id})
    )
    download = _download(acme_member_client, acme_document)

    assert preview.status_code == status.HTTP_200_OK
    assert preview.content == ACME_CONTENT
    assert preview["Content-Disposition"] == 'inline; filename="acme.txt"'
    assert download.status_code == status.HTTP_403_FORBIDDEN


# ---- copy --------------------------------------------------------------------


@pytest.mark.django_db
def test_copy_own_document_into_own_collection(
    acme_admin_client, acme_document, acme_target_collection
):
    response = _copy(acme_admin_client, acme_target_collection, acme_document)

    assert response.status_code == status.HTTP_201_CREATED, response.data
    copied = DocumentMetadata.objects.get(source_collection=acme_target_collection)
    assert copied.document_content_id == acme_document.document_content_id


@pytest.mark.django_db
def test_copy_denied_without_create_permission(
    acme_member_client, acme_document, acme_target_collection
):
    response = _copy(acme_member_client, acme_target_collection, acme_document)

    assert response.status_code == status.HTTP_403_FORBIDDEN
