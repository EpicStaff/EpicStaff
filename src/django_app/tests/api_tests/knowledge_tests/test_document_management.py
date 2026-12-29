"""Document endpoints: list by collection, upload, delete, bulk delete, and the
file-name guard on every stored document."""

import pytest
from django.core.exceptions import SuspiciousFileOperation
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from rest_framework import status

from tables.models.knowledge_models import DocumentMetadata
from tests.error_envelope import error_codes, error_text


@pytest.mark.django_db
def test_list_filtered_by_collection_returns_only_its_documents(
    auth_client, source_collection, empty_collection, multiple_documents
):
    DocumentMetadata.objects.create(
        source_collection=empty_collection,
        document_content=multiple_documents[0].document_content,
        file_name="elsewhere.pdf",
        file_type="pdf",
        file_size=1,
    )

    response = auth_client.get(
        reverse("document-list"), {"collection_id": source_collection.collection_id}
    )

    assert response.status_code == status.HTTP_200_OK
    assert sorted(item["file_name"] for item in response.json()["results"]) == [
        "test_doc_0.pdf",
        "test_doc_1.pdf",
        "test_doc_2.pdf",
    ]


@pytest.mark.django_db
def test_upload_stores_each_file_in_the_collection(
    auth_client, source_collection, test_pdf_file, test_txt_file
):
    response = auth_client.post(
        reverse("document-upload", args=[source_collection.collection_id]),
        {"files": [test_pdf_file, test_txt_file]},
        format="multipart",
    )

    assert response.status_code == status.HTTP_201_CREATED
    assert sorted(document["file_name"] for document in response.json()["documents"]) == [
        "test.pdf",
        "test.txt",
    ]
    assert sorted(
        DocumentMetadata.objects.filter(source_collection=source_collection).values_list(
            "file_name", flat=True
        )
    ) == ["test.pdf", "test.txt"]


@pytest.mark.django_db
@pytest.mark.parametrize("bad_file", ["large_file", "invalid_file_type"], ids=["over-size-limit", "unsupported-type"])
def test_upload_refuses_the_file_and_stores_nothing(auth_client, source_collection, request, bad_file):
    response = auth_client.post(
        reverse("document-upload", args=[source_collection.collection_id]),
        {"files": [request.getfixturevalue(bad_file)]},
        format="multipart",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert not DocumentMetadata.objects.exists()


@pytest.mark.django_db
def test_delete_removes_the_document(auth_client, document_metadata):
    document_id = document_metadata.document_id

    response = auth_client.delete(reverse("document-detail", args=[document_id]))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["document_id"] == document_id
    assert not DocumentMetadata.objects.filter(document_id=document_id).exists()


@pytest.mark.django_db
def test_bulk_delete_deletes_each_listed_document_once_and_skips_unknown_ids(
    auth_client, multiple_documents
):
    document_ids = [document.document_id for document in multiple_documents]

    response = auth_client.post(
        reverse("document-bulk-delete"),
        {"document_ids": [*document_ids, document_ids[0], 99999]},
        format="json",
    )

    assert response.status_code == status.HTTP_200_OK
    assert len(response.json()["deleted_documents"]) == 3
    assert not DocumentMetadata.objects.filter(document_id__in=document_ids).exists()


@pytest.mark.django_db
def test_collection_documents_lists_the_collection_with_its_count(
    auth_client, source_collection, multiple_documents
):
    response = auth_client.get(
        reverse("collection-documents", args=[source_collection.collection_id])
    )

    assert response.status_code == status.HTTP_200_OK
    data = response.json()
    assert data["collection_id"] == source_collection.collection_id
    assert data["document_count"] == 3
    assert len(data["documents"]) == 3


# A stored file_name is joined to a directory when the knowledge service writes
# the document to disk for GraphRAG indexing, so a path would let that write
# land outside the input folder. Uploads cannot express these names — Django
# basenames every UploadedFile.name — so they are written to the model directly.
@pytest.mark.django_db
class TestDocumentFileNameValidation:
    @pytest.mark.parametrize(
        "file_name",
        ["../../../../etc/cron.d/evil.txt", "/etc/passwd", "..\\..\\win.ini", "C:evil.txt", ".."],
    )
    def test_save_rejects_path_as_file_name(self, source_collection, document_content, file_name):
        document = DocumentMetadata(
            source_collection=source_collection,
            document_content=document_content,
            file_name=file_name,
            file_type="txt",
            file_size=1,
        )

        with pytest.raises(SuspiciousFileOperation):
            document.save()

        assert not DocumentMetadata.objects.exists()

    @pytest.mark.parametrize("file_name", ["..hidden.txt", ""])
    def test_save_accepts_plain_file_name(self, source_collection, document_content, file_name):
        document = DocumentMetadata.objects.create(
            source_collection=source_collection,
            document_content=document_content,
            file_name=file_name,
            file_type="txt",
            file_size=1,
        )

        document.refresh_from_db()
        assert document.file_name == file_name

    def test_uploaded_file_name_never_contains_a_path(self, auth_client, source_collection):
        traversal_file = SimpleUploadedFile(
            name="../../../../etc/cron.d/evil.txt", content=b"x", content_type="text/plain"
        )

        response = auth_client.post(
            reverse("document-upload", args=[source_collection.collection_id]),
            {"files": [traversal_file]},
            format="multipart",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert list(DocumentMetadata.objects.values_list("file_name", flat=True)) == ["evil.txt"]
