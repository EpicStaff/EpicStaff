"""Per-item permissions on knowledge sources and on everything that belongs to one.

The custom role "Support" may View knowledge sources by default. The collection "Order
manuals" has no own rule, so it is view-only; an own rule gives the role View, Edit,
Delete and Export on "Refund policies"; an own rule with no actions hides "Payroll
records". Each collection holds one document, a naive RAG with a configuration and a
chunk of that document, and a graph RAG. Documents, RAGs, configurations, chunks and
indexing follow their collection: reading needs View on it, every change Edit.
"""

import hashlib
import re
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from tables.models import DocumentMetadata, SourceCollection, StorageFile
from tables.services.knowledge_services.document_content_storage import DocumentContentStorage
from tables.services.storage_service.manager import StorageManager
from tests.entity_permission_fixtures import (
    client_of,
    denied,
    give_rule,
    make_role,
    rows_of,
    stocked,
    without_digits,
)
from tests.error_envelope import error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403
from tests.storage_tests.in_memory_backend import InMemoryStorageBackend, seed_file

READ, UPDATE, DELETE, EXPORT = (
    Permission.READ,
    Permission.UPDATE,
    Permission.DELETE,
    Permission.EXPORT,
)
KNOWLEDGE = ResourceType.KNOWLEDGE_SOURCES.value
FILES = ResourceType.FILES.value
MISSING_ID = 999_999
MISSING = SimpleNamespace(
    collection=MISSING_ID, document=MISSING_ID, naive_rag=MISSING_ID, config=MISSING_ID,
    graph_rag=MISSING_ID,
)  # fmt: skip
_VIEW_STORAGE_MANAGER = "tables.views.knowledge_views.document_management_views.get_storage_manager"


def ids_of(stock):
    return SimpleNamespace(
        collection=stock.collection.collection_id,
        document=stock.document.document_id,
        naive_rag=stock.naive_rag.naive_rag_id,
        config=stock.config.naive_rag_document_id,
        graph_rag=stock.graph_rag.graph_rag_id,
    )


@pytest.fixture
def support_role(acme):
    return make_role(acme, "Support", **{KNOWLEDGE: int(READ), FILES: int(READ)})


@pytest.fixture
def support_client(django_user_model, acme, support_role):
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support_role)
    return client_of(user, acme)


@pytest.fixture
def knowledge(acme, support_role):
    stocks = SimpleNamespace(
        view_only=stocked(acme, "Order manuals"),
        editable=stocked(acme, "Refund policies"),
        hidden=stocked(acme, "Payroll records"),
    )
    give_rule(support_role, stocks.editable.collection, READ | UPDATE | DELETE | EXPORT)
    give_rule(support_role, stocks.hidden.collection, 0)
    return stocks


def send(client, method, url, body=None):
    if method == "get":
        return client.get(url, body)
    return getattr(client, method)(url, body, format="json")


# ---- every route that names a collection, or something of one, by id ----

# (method, url, body) by the ids of what is asked for.
ROUTES = {
    "collection": lambda i: ("get", f"/api/source-collections/{i.collection}/", None),
    "collection rename": lambda i: (
        "patch", f"/api/source-collections/{i.collection}/", {"collection_name": "x"}
    ),
    "collection delete": lambda i: ("delete", f"/api/source-collections/{i.collection}/", None),
    "available rags": lambda i: (
        "get", f"/api/source-collections/{i.collection}/available-rags/", None
    ),
    "collection documents": lambda i: (
        "get", f"/api/source-collections/{i.collection}/documents/", None
    ),
    "upload": lambda i: ("post", f"/api/documents/source-collection/{i.collection}/upload/", {}),
    "import from storage": lambda i: (
        "post", f"/api/documents/source-collection/{i.collection}/from-storage/", {}
    ),
    "document": lambda i: ("get", f"/api/documents/{i.document}/", None),
    "document preview": lambda i: ("get", f"/api/documents/{i.document}/preview/", None),
    "document content": lambda i: ("get", f"/api/documents/{i.document}/content/", None),
    "document content edit": lambda i: ("put", f"/api/documents/{i.document}/content/", {}),
    "document delete": lambda i: ("delete", f"/api/documents/{i.document}/", None),
    "naive rag of collection": lambda i: (
        "get", f"/api/naive-rag/collections/{i.collection}/naive-rag/", None
    ),
    "naive rag configure": lambda i: (
        "post", f"/api/naive-rag/collections/{i.collection}/naive-rag/", {}
    ),
    "naive rag": lambda i: ("get", f"/api/naive-rag/{i.naive_rag}/", None),
    "naive rag delete": lambda i: ("delete", f"/api/naive-rag/{i.naive_rag}/", None),
    "naive rag initialize": lambda i: (
        "post", f"/api/naive-rag/{i.naive_rag}/document-configs/initialize/", None
    ),
    "document configs": lambda i: ("get", f"/api/naive-rag/{i.naive_rag}/document-configs/", None),
    "document config": lambda i: (
        "get", f"/api/naive-rag/{i.naive_rag}/document-configs/{i.config}/", None
    ),
    "document config update": lambda i: (
        "put", f"/api/naive-rag/{i.naive_rag}/document-configs/{i.config}/", {}
    ),
    "document configs bulk delete": lambda i: (
        "post", f"/api/naive-rag/{i.naive_rag}/document-configs/bulk-delete/", {}
    ),
    "graph rag of collection": lambda i: (
        "get", f"/api/graph-rag/collections/{i.collection}/graph-rag/", None
    ),
    "graph rag": lambda i: ("get", f"/api/graph-rag/{i.graph_rag}/", None),
    "graph rag index config": lambda i: ("put", f"/api/graph-rag/{i.graph_rag}/index-config/", {}),
    "graph rag documents": lambda i: ("get", f"/api/graph-rag/{i.graph_rag}/documents/list/", None),
    "graph rag initialize": lambda i: (
        "post", f"/api/graph-rag/{i.graph_rag}/documents/initialize/", None
    ),
    "graph rag table": lambda i: ("get", f"/api/graph-rag/{i.graph_rag}/tables/entities/", None),
}  # fmt: skip

# The plain API views; each reaches its collection through what its path or body names.
_CHUNKS = "/api/naive-rag/{i.naive_rag}/document-configs/{i.config}"
RAG_API_VIEWS = {
    "process chunking": lambda i: ("post", f"{_CHUNKS.format(i=i)}/process-chunking/", {}),
    "cancel chunking": lambda i: ("delete", f"{_CHUNKS.format(i=i)}/process-chunking/cancel/", None),
    "chunk preview": lambda i: ("get", f"{_CHUNKS.format(i=i)}/chunks/", None),
    "chunk search": lambda i: ("get", f"{_CHUNKS.format(i=i)}/chunks/search/", {"q": "chunk"}),
    "chunks by ids": lambda i: (
        "post", f"{_CHUNKS.format(i=i)}/chunks/by-ids/", {"preview_chunk_ids": [1]}
    ),
    "indexing": lambda i: (
        "post", "/api/process-rag-indexing/",
        {"rag_id": i.naive_rag, "rag_type": "naive", "document_config_ids": [i.config]},
    ),
    "indexing estimate": lambda i: (
        "post", "/api/process-rag-indexing/estimate/",
        {"rag_id": i.naive_rag, "rag_type": "naive", "document_config_ids": [i.config]},
    ),
    "cancel indexing": lambda i: (
        "delete", f"/api/process-rag-indexing/naive/{i.naive_rag}/cancel/", None
    ),
    "naive search params": lambda i: (
        "post", "/api/naive-rag/suggest-search-params/", {"knowledge_collection_id": i.collection}
    ),
    "graph search params": lambda i: (
        "post", "/api/graph-rag/suggest-search-params/",
        {"knowledge_collection_id": i.collection, "search_method": "local"},
    ),
}  # fmt: skip


@pytest.mark.django_db
@pytest.mark.parametrize("route", list(ROUTES))
def test_hidden_item_is_404_like_a_missing_one(support_client, knowledge, route):
    hidden = send(support_client, *ROUTES[route](ids_of(knowledge.hidden)))
    missing = send(support_client, *ROUTES[route](MISSING))

    assert hidden.status_code == 404, hidden.content
    assert without_digits(hidden) == without_digits(missing)


@pytest.mark.django_db
@pytest.mark.parametrize("view", list(RAG_API_VIEWS))
def test_every_rag_api_view_answers_404_for_a_hidden_collection(support_client, knowledge, view):
    hidden = send(support_client, *RAG_API_VIEWS[view](ids_of(knowledge.hidden)))
    missing = send(support_client, *RAG_API_VIEWS[view](MISSING))

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()


@pytest.mark.django_db
@pytest.mark.parametrize("view", list(RAG_API_VIEWS))
def test_rag_api_view_answers_403_for_every_id_without_the_type_permission(
    django_user_model, acme, knowledge, view
):
    role = make_role(acme, "Outsider", **{FILES: int(READ)})
    user = django_user_model.objects.create_user(
        email="outsider@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    client = client_of(user, acme)

    answers = [
        send(client, *RAG_API_VIEWS[view](ids))
        for ids in (ids_of(knowledge.view_only), ids_of(knowledge.hidden), MISSING)
    ]

    assert {answer.status_code for answer in answers} == {403}, answers[0].content
    assert answers[0].json() == answers[1].json() == answers[2].json()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("route", "action"),
    [
        *((route, "update") for route in [
            "collection rename", "upload", "import from storage", "document delete",
            "document content edit",
            "naive rag configure", "naive rag delete", "naive rag initialize",
            "document config update", "document configs bulk delete", "graph rag index config",
            "graph rag initialize",
        ]),
        ("collection delete", "delete"),
    ],
)  # fmt: skip
def test_without_the_action_is_403(support_client, knowledge, route, action):
    response = send(support_client, *ROUTES[route](ids_of(knowledge.view_only)))

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(knowledge.view_only.collection, action)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "view",
    ["process chunking", "cancel chunking", "indexing", "indexing estimate", "cancel indexing"],
)
def test_rag_api_view_that_changes_needs_edit_on_the_collection(support_client, knowledge, view):
    response = send(support_client, *RAG_API_VIEWS[view](ids_of(knowledge.view_only)))

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(knowledge.view_only.collection, "update")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("routes", "route"),
    [
        *((ROUTES, route) for route in [
            "collection", "available rags", "collection documents", "document",
            "document preview", "document content", "naive rag of collection", "naive rag", "document configs",
            "document config", "graph rag of collection", "graph rag", "graph rag documents",
        ]),
        *((RAG_API_VIEWS, view) for view in ["chunk preview", "chunk search", "chunks by ids"]),
    ],
)  # fmt: skip
def test_reading_a_view_only_collection_passes(support_client, knowledge, routes, route):
    response = send(support_client, *routes[route](ids_of(knowledge.view_only)))

    assert response.status_code == 200, response.content


@pytest.mark.django_db
def test_with_the_action_passes(support_client, knowledge):
    editable = ids_of(knowledge.editable)

    renamed = send(support_client, *ROUTES["collection rename"](editable))
    document_deleted = send(support_client, *ROUTES["document delete"](editable))
    deleted = send(support_client, *ROUTES["collection delete"](editable))

    assert renamed.status_code == 200, renamed.content
    assert renamed.json()["collection_name"] == "x"
    assert document_deleted.status_code == 200, document_deleted.content
    assert not DocumentMetadata.objects.filter(pk=editable.document).exists()
    assert deleted.status_code == 200, deleted.content
    assert not SourceCollection.objects.filter(pk=editable.collection).exists()


# ---- lists ----


@pytest.mark.django_db
def test_collection_list_omits_hidden(support_client, knowledge):
    response = support_client.get("/api/source-collections/")

    assert response.status_code == 200, response.content
    assert {row["collection_name"]: row["entity_actions_allowed"] for row in rows_of(response)} == {
        "Order manuals": ["read"],
        "Refund policies": ["read", "update", "delete", "export"],
    }


@pytest.mark.django_db
def test_document_list_of_a_hidden_collection_is_empty_or_404(support_client, knowledge):
    every_document = support_client.get("/api/documents/")
    of_hidden = support_client.get("/api/documents/", {"collection_id": knowledge.hidden.collection.pk})
    of_missing = support_client.get("/api/documents/", {"collection_id": MISSING_ID})
    nested_hidden = support_client.get(f"/api/source-collections/{knowledge.hidden.collection.pk}/documents/")
    nested_missing = support_client.get(f"/api/source-collections/{MISSING_ID}/documents/")

    assert {row["file_name"] for row in rows_of(every_document)} == {
        "Order manuals.txt",
        "Refund policies.txt",
    }
    assert of_hidden.status_code == 200, of_hidden.content
    assert rows_of(of_hidden) == rows_of(of_missing) == []
    assert nested_hidden.status_code == 404, nested_hidden.content
    assert nested_hidden.json() == nested_missing.json()


@pytest.mark.django_db
def test_chunk_list_omits_hidden_and_its_filter_answers_a_hidden_config_like_a_missing_one(
    support_client, knowledge
):
    url = "/api/naive-rag-document-chunks/"

    every_chunk = support_client.get(url)
    of_hidden = support_client.get(url, {"naive_rag_document_config": knowledge.hidden.config.pk})
    of_missing = support_client.get(url, {"naive_rag_document_config": MISSING_ID})

    assert {row["text"] for row in rows_of(every_chunk)} == {
        "Order manuals chunk",
        "Refund policies chunk",
    }
    assert of_hidden.status_code == 200, of_hidden.content
    assert of_hidden.json() == of_missing.json()


# ---- bulk deletes ----


@pytest.mark.django_db
def test_collection_bulk_delete_is_all_or_nothing(support_client, knowledge):
    url = "/api/source-collections/bulk-delete/"
    view_only, editable, hidden = (
        knowledge.view_only.collection, knowledge.editable.collection, knowledge.hidden.collection
    )  # fmt: skip

    with_view_only = support_client.post(
        url, {"collection_ids": [editable.pk, view_only.pk]}, format="json"
    )
    with_hidden = support_client.post(
        url, {"collection_ids": [editable.pk, hidden.pk]}, format="json"
    )

    assert with_view_only.status_code == 403, with_view_only.content
    assert error_context(with_view_only.json())["denied_entities"] == denied(view_only, "delete")
    # A hidden id is left out like a missing one; the rest is deleted.
    assert with_hidden.status_code == 200, with_hidden.content
    assert with_hidden.json()["deleted_count"] == 1
    assert set(SourceCollection.objects.values_list("collection_name", flat=True)) == {
        "Order manuals",
        "Payroll records",
    }


@pytest.mark.django_db
def test_document_bulk_delete_needs_edit_on_every_collection(support_client, knowledge):
    url = "/api/documents/bulk-delete/"
    view_only, editable, hidden = knowledge.view_only, knowledge.editable, knowledge.hidden

    with_view_only = support_client.post(
        url, {"document_ids": [editable.document.pk, view_only.document.pk]}, format="json"
    )
    with_hidden = support_client.post(
        url, {"document_ids": [editable.document.pk, hidden.document.pk]}, format="json"
    )

    assert with_view_only.status_code == 403, with_view_only.content
    assert error_context(with_view_only.json())["denied_entities"] == denied(view_only.collection, "update")
    assert with_hidden.status_code == 200, with_hidden.content
    assert with_hidden.json()["deleted_documents"] == [
        {
            "document_id": editable.document.pk,
            "file_name": "Refund policies.txt",
            "collection_id": editable.collection.pk,
        }
    ]
    assert set(DocumentMetadata.objects.values_list("file_name", flat=True)) == {
        "Order manuals.txt",
        "Payroll records.txt",
    }


# ---- documents: upload, download, copy ----


@pytest.mark.django_db
def test_upload_into_a_view_only_collection_is_403(support_client, knowledge):
    view_only = knowledge.view_only.collection

    response = support_client.post(
        f"/api/documents/source-collection/{view_only.pk}/upload/",
        {"files": [SimpleUploadedFile("new.txt", b"new text", content_type="text/plain")]},
        format="multipart",
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(view_only, "update")
    assert not DocumentMetadata.objects.filter(file_name="new.txt").exists()


@pytest.mark.django_db
def test_document_download_needs_export_on_the_collection(support_client, knowledge):
    def download(*documents):
        ids = ",".join(str(document.pk) for document in documents)
        return support_client.get("/api/documents/download/", {"document_ids": ids})

    view_only = download(knowledge.view_only.document)
    hidden = download(knowledge.editable.document, knowledge.hidden.document)
    missing = support_client.get(
        "/api/documents/download/",
        {"document_ids": f"{knowledge.editable.document.pk},{MISSING_ID}"},
    )
    exportable = download(knowledge.editable.document)

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(knowledge.view_only.collection, "export")
    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert exportable.status_code == 200, exportable.content
    assert exportable.content == b"Refund policies text"


@pytest.mark.django_db
def test_document_copy_needs_view_on_the_source_and_edit_on_the_target(
    support_client, knowledge
):
    view_only, editable, hidden = knowledge.view_only, knowledge.editable, knowledge.hidden

    def copy(target, *documents):
        return support_client.post(
            "/api/documents/copy/",
            {"collection_id": target, "document_ids": [document.pk for document in documents]},
            format="json",
        )

    into_view_only = copy(view_only.collection.pk, editable.document)
    into_hidden = copy(hidden.collection.pk, editable.document)
    into_missing = copy(MISSING_ID, editable.document)
    from_view_only = copy(editable.collection.pk, view_only.document)
    from_hidden = copy(editable.collection.pk, hidden.document)
    from_missing = copy(editable.collection.pk, SimpleNamespace(pk=MISSING_ID))
    allowed = copy(editable.collection.pk, editable.document)

    assert into_view_only.status_code == 403, into_view_only.content
    assert error_context(into_view_only.json())["denied_entities"] == denied(view_only.collection, "update")
    # A collection the caller cannot view answers like a missing one.
    assert into_hidden.status_code == 400, into_hidden.content
    assert [(item["code"], item["attr"]) for item in into_hidden.json()["errors"]] == [
        ("collection_not_found", "collection_id")
    ]
    assert without_digits(into_hidden) == without_digits(into_missing)
    # View on the source is enough: a copy asks no Export.
    assert from_view_only.status_code == 201, from_view_only.content
    assert from_hidden.status_code == 400, from_hidden.content
    assert without_digits(from_hidden) == without_digits(from_missing)
    # Copying a document into its own collection is skipped, not refused.
    assert allowed.status_code == 201, allowed.content
    assert DocumentMetadata.objects.filter(source_collection=editable.collection).count() == 2


# ---- editing the text of a document whose file other collections share ----


def shared_copy(document, collection):
    """A document of `collection` using the same stored file as `document`."""
    return DocumentMetadata.objects.create(
        source_collection=collection,
        document_content=document.document_content,
        file_name=document.file_name,
        file_type=document.file_type,
        file_size=document.file_size,
    )


def edit_text(client, document, scope):
    return client.put(
        f"/api/documents/{document.pk}/content/",
        {
            "file": SimpleUploadedFile(document.file_name, b"new text", content_type="text/plain"),
            "content_hash": document.document_content.content_hash,
            "scope": scope,
        },
        format="multipart",
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("copy_in", "named", "has_hidden"),
    [("view_only", True, False), ("hidden", False, True)],
)
def test_editing_a_shared_file_everywhere_needs_edit_on_every_collection_it_reaches(
    support_client, knowledge, copy_in, named, has_hidden
):
    document = knowledge.editable.document
    reached = getattr(knowledge, copy_in).collection
    copy = shared_copy(document, reached)
    old_content_id = document.document_content_id

    response = edit_text(support_client, document, "all_collections")

    assert response.status_code == 403, response.content
    assert error_codes(response.json())[0] == "entity_permission_denied"
    assert error_context(response.json())["denied_entities"] == (denied(reached, "update") if named else [])
    assert error_context(response.json())["has_hidden_denied_entities"] is has_hidden
    assert "Payroll records" not in response.content.decode()
    document.refresh_from_db()
    copy.refresh_from_db()
    assert document.document_content_id == copy.document_content_id == old_content_id
    assert document.document_content.content_hash == copy.document_content.content_hash


@pytest.mark.django_db
def test_a_refused_shared_file_edit_never_reaches_the_object_store(support_client, knowledge):
    document = knowledge.editable.document
    shared_copy(document, knowledge.view_only.collection)

    with patch.object(DocumentContentStorage, "exists") as exists:
        response = edit_text(support_client, document, "all_collections")

    assert response.status_code == 403, response.content
    exists.assert_not_called()


@pytest.mark.django_db
def test_editing_only_this_collection_asks_nothing_of_the_collections_sharing_the_file(
    support_client, knowledge
):
    document = knowledge.editable.document
    copy = shared_copy(document, knowledge.hidden.collection)

    response = edit_text(support_client, document, "this_collection")

    assert response.status_code == 200, response.content
    document.refresh_from_db()
    copy.refresh_from_db()
    assert document.document_content.content_hash == hashlib.sha256(b"new text").hexdigest()
    assert copy.document_content.content_hash != document.document_content.content_hash


@pytest.mark.django_db
def test_editing_a_shared_file_everywhere_passes_with_edit_on_every_collection_it_reaches(
    support_client, support_role, acme, knowledge
):
    document = knowledge.editable.document
    archive = stocked(acme, "Refund archive").collection
    give_rule(support_role, archive, READ | UPDATE)
    copy = shared_copy(document, archive)

    response = edit_text(support_client, document, "all_collections")

    assert response.status_code == 200, response.content
    copy.refresh_from_db()
    assert copy.document_content.content_hash == hashlib.sha256(b"new text").hexdigest()


@pytest.mark.django_db
def test_shared_collections_show_a_hidden_one_by_name_without_its_id(support_client, knowledge):
    document = knowledge.editable.document
    shared_copy(document, knowledge.view_only.collection)
    shared_copy(document, knowledge.hidden.collection)

    detail = support_client.get(f"/api/documents/{document.pk}/")
    for_editing = support_client.get(f"/api/documents/{document.pk}/content/")

    expected = [
        {"collection_id": knowledge.view_only.collection.pk, "collection_name": "Order manuals"},
        {"collection_id": None, "collection_name": "Payroll records"},
    ]
    assert detail.status_code == 200, detail.content
    assert detail.json()["shared_with_collections"] == expected
    assert for_editing.status_code == 200, for_editing.content
    assert for_editing.json()["shared_with_collections"] == expected


# ---- import from storage ----


@pytest.fixture
def storage_manager():
    manager = StorageManager(InMemoryStorageBackend(organization_prefix=""))
    with patch(_VIEW_STORAGE_MANAGER, return_value=manager):
        yield manager


@pytest.mark.django_db
def test_import_from_storage_needs_export_on_each_file_chosen_by_id(
    support_client, support_role, acme, knowledge, storage_manager
):
    def stored(path):
        seed_file(storage_manager._backend, acme.id, path, f"{path} bytes".encode())
        return StorageFile.objects.get(org=acme, path=path)

    view_only_file = stored("notes.txt")
    exportable_file = stored("prices.txt")
    hidden_file = stored("salaries.txt")
    unsupported_without_export = stored("sheet.xlsx")
    give_rule(support_role, exportable_file, READ | EXPORT)
    give_rule(support_role, hidden_file, 0)
    target = knowledge.editable.collection

    def import_into(collection_id, *files):
        return support_client.post(
            f"/api/documents/source-collection/{collection_id}/from-storage/",
            {"storage_file_ids": [file.pk for file in files]},
            format="json",
        )

    hidden = import_into(target.pk, exportable_file, hidden_file)
    missing = import_into(target.pk, exportable_file, SimpleNamespace(pk=MISSING_ID))
    without_export = import_into(target.pk, exportable_file, view_only_file)
    into_view_only = import_into(knowledge.view_only.collection.pk, exportable_file)
    # Skipped as an unsupported type before Export is asked: not a refusal.
    exportable = import_into(target.pk, exportable_file, unsupported_without_export)

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert without_export.status_code == 403, without_export.content
    assert error_context(without_export.json())["denied_entities"] == [
        {"entity_type": "file", "id": view_only_file.pk, "name": "notes.txt", "action": "export"}
    ]
    assert into_view_only.status_code == 403, into_view_only.content
    assert error_context(into_view_only.json())["denied_entities"] == denied(knowledge.view_only.collection, "update")
    assert exportable.status_code == 201, exportable.content
    assert [row["reason"] for row in exportable.json()["skipped"]] == ["unsupported_type"]
    assert set(DocumentMetadata.objects.filter(source_collection=target).values_list(
        "file_name", flat=True
    )) == {"Refund policies.txt", "prices.txt"}  # fmt: skip


@pytest.mark.django_db
def test_import_from_storage_through_a_folder_takes_what_the_caller_may_export(
    support_client, support_role, acme, knowledge, storage_manager
):
    for path in ("shared/handbook.txt", "shared/notes.txt", "shared/bonuses.txt"):
        seed_file(storage_manager._backend, acme.id, path, f"{path} bytes".encode())
    folder, handbook, notes, bonuses = (
        StorageFile.objects.get(org=acme, path=path)
        for path in ("shared/", "shared/handbook.txt", "shared/notes.txt", "shared/bonuses.txt")
    )
    give_rule(support_role, folder, READ | EXPORT)
    give_rule(support_role, notes, READ)
    give_rule(support_role, bonuses, 0)
    target = knowledge.editable.collection

    response = support_client.post(
        f"/api/documents/source-collection/{target.pk}/from-storage/",
        {"storage_file_ids": [folder.pk]},
        format="json",
    )

    assert response.status_code == 201, response.content
    assert [document["file_name"] for document in response.json()["documents"]] == ["handbook.txt"]
    # The file without Export is reported; the hidden one appears nowhere.
    assert response.json()["skipped"] == [
        {"storage_file_id": notes.pk, "path": "shared/notes.txt", "reason": "export_not_allowed"}
    ]
    assert "bonuses" not in response.content.decode()
