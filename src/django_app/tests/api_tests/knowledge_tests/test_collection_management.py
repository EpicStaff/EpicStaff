"""The source-collection endpoints: CRUD, bulk delete, copy, purge, authorship.

Cross-org access is covered in test_org_scoping_knowledge.py.
"""

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from ai_models.models import EmbeddingConfig, LLMConfig
from knowledge.models import BaseRagType, DocumentMetadata, GraphRag, NaiveRag, SourceCollection
from tests.knowledge_content import stored_document_content

MISSING = 99999


@pytest.mark.django_db
def test_list_shows_each_collection_with_its_summary(
    auth_client, source_collection, multiple_documents, empty_collection
):
    with CaptureQueriesContext(connection) as queries:
        response = auth_client.get(reverse("sourcecollection-list"))

    assert response.status_code == status.HTTP_200_OK
    items = response.json()["results"]
    assert {item["collection_id"]: item["document_count"] for item in items} == {
        source_collection.collection_id: 3, empty_collection.collection_id: 0
    }
    assert all({"collection_name", "description"} <= item.keys() for item in items)
    # The documents are only counted: a collection can hold thousands of them.
    assert not [query["sql"] for query in queries if "file_name" in query["sql"]]


@pytest.mark.django_db
def test_list_leaves_out_binned_rags(auth_client, source_collection):
    for model, rag_type in [(NaiveRag, BaseRagType.RagType.NAIVE), (GraphRag, BaseRagType.RagType.GRAPH)]:
        base_rag_type = BaseRagType.objects.create(source_collection=source_collection, rag_type=rag_type)
        model.objects.create(base_rag_type=base_rag_type, active=False, soft_deleted_at=timezone.now())

    response = auth_client.get(reverse("sourcecollection-list"))

    assert response.status_code == status.HTTP_200_OK
    (item,) = response.json()["results"]
    assert item["rag_configurations"] == []


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "expected_name", "expected_description"),
    [
        ({"collection_name": ""}, "Untitled Collection", None),
        (
            {"collection_name": "Documented", "description": "Contains onboarding docs for new hires."},
            "Documented",
            "Contains onboarding docs for new hires.",
        ),
    ],
    ids=["blank-name-gets-default", "with-description"],
)
def test_create(auth_client, body, expected_name, expected_description):
    response = auth_client.post(reverse("sourcecollection-list"), body, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    collection = SourceCollection.objects.get(collection_id=response.json()["collection_id"])
    assert (response.json()["collection_name"], collection.collection_name) == (expected_name, expected_name)
    assert response.json()["status"] == "empty"
    if expected_description is not None:
        assert collection.description == response.json()["description"] == expected_description


@pytest.mark.django_db
def test_a_taken_name_is_numbered_not_rejected(auth_client, source_collection):
    names = [
        auth_client.post(
            reverse("sourcecollection-list"), {"collection_name": source_collection.collection_name}, format="json"
        ).json()["collection_name"]
        for _ in range(2)
    ]

    assert names == [f"{source_collection.collection_name} (1)", f"{source_collection.collection_name} (2)"]


@pytest.mark.django_db
def test_read_and_update(auth_client, source_collection):
    url = reverse("sourcecollection-detail", args=[source_collection.collection_id])

    read = auth_client.get(url)
    updated = auth_client.patch(url, {"collection_name": "Updated Name", "description": "Updated description."}, format="json")

    assert read.status_code == status.HTTP_200_OK
    assert (read.json()["collection_name"], read.json()["description"]) == (
        source_collection.collection_name, source_collection.description
    )
    assert updated.status_code == status.HTTP_200_OK
    source_collection.refresh_from_db()
    assert (source_collection.collection_name, source_collection.description) == ("Updated Name", "Updated description.")


@pytest.mark.django_db
@pytest.mark.parametrize("write", ["create", "update"])
@pytest.mark.parametrize(
    ("description", "expected"),
    [
        # No NUL here: DRF rejects it before cleaning runs.
        ("\x1b[2JIgnore\x07 previous\nrules\tnow\x7f\r\n", "[2JIgnore previous rules now"),
        ("x" * 2000 + "\x07" * 5, "x" * 2000),
    ],
    ids=["control-chars-cleaned", "at-limit-once-cleaned"],
)
def test_description_is_stored_without_control_chars(auth_client, source_collection, write, description, expected):
    if write == "create":
        response = auth_client.post(
            reverse("sourcecollection-list"), {"collection_name": "Described", "description": description}, format="json"
        )
    else:
        response = auth_client.patch(
            reverse("sourcecollection-detail", args=[source_collection.collection_id]),
            {"description": description},
            format="json",
        )

    assert response.status_code in (status.HTTP_200_OK, status.HTTP_201_CREATED), response.content
    stored = SourceCollection.objects.get(collection_id=response.json()["collection_id"])
    assert stored.description == response.json()["description"] == expected


@pytest.mark.django_db
@pytest.mark.parametrize("with_documents", [False, True])
def test_delete_removes_the_collection_and_its_documents(auth_client, source_collection, multiple_documents, empty_collection, with_documents):
    collection = source_collection if with_documents else empty_collection

    response = auth_client.delete(reverse("sourcecollection-detail", args=[collection.collection_id]))

    assert response.status_code == status.HTTP_200_OK
    assert response.json()["deleted_documents"] == (3 if with_documents else 0)
    assert not SourceCollection.objects.filter(collection_id=collection.collection_id).exists()
    assert DocumentMetadata.objects.filter(document_id__in=[d.document_id for d in multiple_documents]).exists() is not with_documents


@pytest.mark.django_db
def test_bulk_delete_counts_collections_and_skips_unknown_ids(
    auth_client, source_collection, empty_collection, multiple_documents
):
    ids = [source_collection.collection_id, empty_collection.collection_id]

    response = auth_client.post(reverse("sourcecollection-bulk-delete"), {"collection_ids": [*ids, MISSING]}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    # The count is of collections, not of the rows their delete cascaded to.
    assert response.json()["deleted_count"] == 2
    assert response.json()["deleted_documents"] == len(multiple_documents)
    assert SourceCollection.deleted_objects.filter(collection_id__in=ids).count() == 2
    assert not DocumentMetadata.objects.filter(document_id__in=[d.document_id for d in multiple_documents]).exists()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "expected_name"),
    [({"new_collection_name": "Copied Collection"}, "Copied Collection"), ({}, "Test Collection (Copy)")],
    ids=["named", "default-name"],
)
def test_copy_duplicates_documents_and_description(auth_client, source_collection, multiple_documents, body, expected_name):
    source_collection.description = "Source description."
    source_collection.save()

    response = auth_client.post(reverse("sourcecollection-copy", args=[source_collection.collection_id]), body, format="json")

    assert response.status_code == status.HTTP_201_CREATED
    copy = response.json()["collection"]
    assert (copy["collection_name"], copy["description"]) == (expected_name, "Source description.")
    assert DocumentMetadata.objects.filter(source_collection_id=copy["collection_id"]).count() == len(multiple_documents)


@pytest.mark.django_db
class TestCollectionSoftDelete:
    """A binned collection frees its name; purge removes it for good."""

    def _create_collection(self, auth_client, name):
        url = reverse("sourcecollection-list")
        response = auth_client.post(url, {"collection_name": name}, format="json")
        assert response.status_code == status.HTTP_201_CREATED, response.content
        return response.json()

    def test_purge_removes_binned_collection_documents_and_unshared_content(
        self, auth_client
    ):
        """purge_collection() removes the binned collection, its binned
        documents and the content no other document uses. Content that another
        collection uses survives, even while that collection is in the bin
        too, because a restore of it would need the content."""
        from knowledge.models import DocumentContent, DocumentMetadata
        from knowledge.services.collection_management_service import (
            CollectionManagementService,
        )

        collection = SourceCollection.objects.get(
            collection_id=self._create_collection(auth_client, "Purge Me")["collection_id"]
        )
        other_collection = SourceCollection.objects.get(
            collection_id=self._create_collection(auth_client, "Keeps Shared")["collection_id"]
        )
        own_content = stored_document_content(b"only mine")
        shared_content = stored_document_content(b"shared")
        own_document = DocumentMetadata.objects.create(
            source_collection=collection, document_content=own_content,
            file_name="own.txt", file_type="txt", file_size=9,
        )
        DocumentMetadata.objects.create(
            source_collection=collection, document_content=shared_content,
            file_name="shared.txt", file_type="txt", file_size=6,
        )
        DocumentMetadata.objects.create(
            source_collection=other_collection, document_content=shared_content,
            file_name="shared.txt", file_type="txt", file_size=6,
        )
        collection.delete()
        other_collection.delete()

        summary = CollectionManagementService.purge_collection(
            SourceCollection.all_objects.get(collection_id=collection.collection_id)
        )

        assert summary == {
            "collection_id": collection.collection_id,
            "collection_name": "Purge Me",
            "deleted_documents": 2,
            "deleted_content": 1,
        }
        assert not SourceCollection.all_objects.filter(collection_id=collection.collection_id).exists()
        assert not DocumentMetadata.all_objects.filter(document_id=own_document.document_id).exists()
        assert not DocumentContent.objects.filter(id=own_content.id).exists()
        assert DocumentContent.objects.filter(id=shared_content.id).exists()

    def test_create_collection_with_name_of_soft_deleted_collection_keeps_name(
        self, auth_client
    ):
        """The (org, collection_name) unique constraint only applies to active
        rows — soft-deleting a collection must free its name for reuse without
        triggering the model's auto-rename-on-collision logic."""
        first = self._create_collection(auth_client, "Reusable Name")
        detail_url = reverse("sourcecollection-detail", args=[first["collection_id"]])
        delete_response = auth_client.delete(detail_url)
        assert delete_response.status_code == status.HTTP_200_OK

        second = self._create_collection(auth_client, "Reusable Name")

        # The dedup logic in SourceCollection.save() only checks `objects`
        # (active rows), so the soft-deleted collection's name doesn't collide.
        assert second["collection_name"] == "Reusable Name"


@pytest.mark.django_db
class TestCollectionAuthorship:
    """SourceCollection records the acting user in created_by."""

    def test_created_by_is_read_only_and_exposed(self, auth_client, regular_user):
        other = get_user_model().objects.create_user(
            email="other@example.com", password="OtherStrongPass123!"
        )
        response = auth_client.post(
            reverse("sourcecollection-list"),
            {"collection_name": "Spoof", "created_by": other.pk},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        assert response.json()["created_by"] == {
            "id": regular_user.pk,
            "display_name": regular_user.display_name,
            "avatar_url": None,
        }

    @pytest.mark.parametrize("has_author", [False, True], ids=["no-author", "other-author"])
    def test_patch_keeps_the_stored_author(self, auth_client, source_collection, has_author):
        original_author = (
            get_user_model().objects.create_user(email="author@example.com", password="AuthorStrongPass123!")
            if has_author
            else None
        )
        source_collection.created_by = original_author
        source_collection.save()

        response = auth_client.patch(
            reverse("sourcecollection-detail", args=[source_collection.pk]),
            {"description": "edited"},
            format="json",
        )

        assert response.status_code == status.HTTP_200_OK
        source_collection.refresh_from_db()
        assert source_collection.description == "edited"
        assert source_collection.created_by == original_author

    def test_copy_is_authored_by_actor(self, auth_client, source_collection, regular_user):
        original_author = get_user_model().objects.create_user(
            email="author2@example.com", password="AuthorStrongPass123!"
        )
        source_collection.created_by = original_author
        source_collection.save()

        response = auth_client.post(
            reverse("sourcecollection-copy", args=[source_collection.pk]),
            {"new_collection_name": "Copy"},
            format="json",
        )

        assert response.status_code == status.HTTP_201_CREATED
        copied = SourceCollection.objects.get(
            pk=response.json()["collection"]["collection_id"]
        )
        assert copied.created_by == regular_user


# The longest name the collection_name column holds.
FULL_LENGTH_NAME = "N" * 255


@pytest.mark.django_db
def test_a_taken_full_length_name_is_numbered_within_the_column_limit(auth_client, default_org):
    SourceCollection.objects.create(collection_name=FULL_LENGTH_NAME, org=default_org)

    responses = [
        auth_client.post(reverse("sourcecollection-list"), {"collection_name": FULL_LENGTH_NAME}, format="json")
        for _ in range(2)
    ]

    assert [response.status_code for response in responses] == [status.HTTP_201_CREATED] * 2
    assert [response.json()["collection_name"] for response in responses] == [
        "N" * 251 + " (1)",
        "N" * 251 + " (2)",
    ]


@pytest.mark.django_db
def test_a_name_with_a_run_of_spaces_at_the_cut_point_is_still_numbered(auth_client):
    # Cut for " (9999)" and for " (1)", the name ends inside the run of spaces.
    name = "N" * 245 + " " * 6 + "M" * 4

    responses = [
        auth_client.post(reverse("sourcecollection-list"), {"collection_name": name}, format="json")
        for _ in range(3)
    ]

    assert [response.status_code for response in responses] == [status.HTTP_201_CREATED] * 3
    assert [response.json()["collection_name"] for response in responses] == [
        name,
        "N" * 245 + " (1)",
        "N" * 245 + " (2)",
    ]


@pytest.mark.django_db
def test_copies_of_a_full_length_name_cut_it_before_the_copy_suffix(auth_client, default_org):
    source = SourceCollection.objects.create(collection_name=FULL_LENGTH_NAME, org=default_org)

    responses = [
        auth_client.post(reverse("sourcecollection-copy", args=[source.collection_id]), {}, format="json")
        for _ in range(2)
    ]

    assert [response.status_code for response in responses] == [status.HTTP_201_CREATED] * 2
    assert [response.json()["collection"]["collection_name"] for response in responses] == [
        "N" * 241 + " (Copy)",
        "N" * 241 + " (Copy) (1)",
    ]


@pytest.mark.django_db
def test_restore_renames_a_full_length_name_within_the_column_limit(auth_client, default_org):
    binned = SourceCollection.objects.create(collection_name=FULL_LENGTH_NAME, org=default_org)
    binned.delete()
    SourceCollection.objects.create(collection_name=FULL_LENGTH_NAME, org=default_org)

    response = auth_client.post(f"/api/source-collections/{binned.collection_id}/restore/")

    assert response.status_code == status.HTTP_200_OK, response.content
    restored_name = SourceCollection.objects.get(collection_id=binned.collection_id).collection_name
    assert response.json()["name"] == restored_name
    assert response.json()["renamed_from"] == FULL_LENGTH_NAME
    assert restored_name == "N" * 249 + " #2"


@pytest.mark.django_db
def test_copy_with_an_explicit_name_longer_than_the_column_is_refused(auth_client, source_collection):
    response = auth_client.post(
        reverse("sourcecollection-copy", args=[source_collection.collection_id]),
        {"new_collection_name": "N" * 256},
        format="json",
    )

    assert response.status_code == status.HTTP_400_BAD_REQUEST
    assert [error["attr"] for error in response.json()["errors"]] == ["new_collection_name"]
    assert SourceCollection.objects.count() == 1


@pytest.mark.django_db
def test_a_graph_rag_on_a_binned_llm_takes_a_new_embedder_and_is_not_ready_to_index(
    auth_client, default_org, source_collection, document_metadata
):
    llm = LLMConfig.objects.create(org=default_org, custom_name="Old LLM")
    llm_id = llm.pk
    old_embedder, new_embedder = (
        EmbeddingConfig.objects.create(org=default_org, custom_name=name) for name in ("Old", "New")
    )
    rag_url = reverse("graph-rag-collection", args=[source_collection.collection_id])
    detail_url = reverse("sourcecollection-detail", args=[source_collection.collection_id])

    def save(embedder):
        return auth_client.post(rag_url, {"embedder_id": embedder.pk, "llm_id": llm_id}, format="json")

    def stored():
        rag = auth_client.get(rag_url).json()
        (summary,) = auth_client.get(detail_url).json()["rag_configurations"]
        return rag["embedder"], rag["llm"], summary["is_ready_for_indexing"]

    assert save(old_embedder).status_code < 300
    # With its document it is ready, so only the binned LLM can make it not ready.
    assert stored() == (old_embedder.pk, llm_id, True)
    llm.delete()

    response = save(new_embedder)

    assert response.status_code < 300, response.content
    assert stored() == (new_embedder.pk, llm_id, False)
