"""Import from storage into a collection: files and folders of the organization's storage become documents.

`POST /api/documents/source-collection/<id>/from-storage/` takes storage file and folder ids and
copies the files into the collection as new documents (the storage file stays where it is).
Folders expand to every file beneath them. Files the collection cannot take are skipped with a
reason (unsupported type, duplicate) instead of failing the import; when nothing is left, the
request is refused with 400 `nothing_to_import` and the same `skipped` list. An imported
document lists like an uploaded one, serves the stored bytes and can be indexed.
"""

import uuid

import pytest

from fixtures.llm import Quickstart
from helpers.api import ApiClient, assert_error, assert_field_error
from helpers.bootstrap import unique_suffix
from helpers.knowledge import create_naive_rag, document_config_ids, index_naive_rag, indexed_chunks, set_chunking
from helpers.mock_llm import MockLlmClient

STORAGE_UPLOAD_PATH = "/api/storage/upload/stream"
TEXT_FILE = "import-a.txt"
MARKDOWN_FILE = "import-b.md"
UNSUPPORTED_FILE = "import-c.png"
UNSUPPORTED_BYTES = b"\x89PNG not a document"
MISSING_ID = 2_000_000_000


def import_path(collection_id: int) -> str:
    return f"/api/documents/source-collection/{collection_id}/from-storage/"


def upload_to_storage(client: ApiClient, folder: str, file_name: str, content: bytes) -> None:
    client.post(
        STORAGE_UPLOAD_PATH,
        params={"path": folder, "filename": file_name},
        content=content,
        headers={"Content-Type": "application/octet-stream"},
    )


def storage_id(client: ApiClient, parent: str, name: str) -> int:
    """The id of the file or folder `name` listed in `parent` (an empty path is the root)."""
    items = client.get("/api/storage/list/", params={"path": parent}).json()["items"]
    [item] = [item for item in items if item["name"] == name]
    return item["id"]


def new_collection(client: ApiClient) -> int:
    return client.post(
        "/api/source-collections/", json={"collection_name": f"e2e-import-{unique_suffix()}"}, expect=201
    ).json()["collection_id"]


def listed_documents(client: ApiClient, collection_id: int) -> dict:
    return client.get(f"/api/source-collections/{collection_id}/documents/").json()


@pytest.fixture(scope="module")
def token() -> str:
    return f"E2E-TOKEN-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def text_bytes(token: str) -> bytes:
    return f"The imported text file holds the token {token}.\n".encode()


@pytest.fixture(scope="module")
def storage_folder(user_client: ApiClient, text_bytes: bytes) -> str:
    """A storage folder with a text file, a Markdown file and a file type no collection takes."""
    folder = f"e2e-import-{unique_suffix()}"
    upload_to_storage(user_client, folder, TEXT_FILE, text_bytes)
    upload_to_storage(user_client, folder, MARKDOWN_FILE, b"# Imported\nA Markdown file from storage.\n")
    upload_to_storage(user_client, folder, UNSUPPORTED_FILE, UNSUPPORTED_BYTES)
    return folder


def test_imported_file_becomes_a_document(user_client: ApiClient, storage_folder: str, text_bytes: bytes) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)

    body = user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=201).json()

    [document] = body["documents"]
    assert (document["file_name"], document["file_type"], document["file_size"]) == (TEXT_FILE, "txt", len(text_bytes))
    assert document["source_collection"] == collection_id
    assert body["skipped"] == []
    assert "1" in body["message"]
    listed = listed_documents(user_client, collection_id)
    assert listed["document_count"] == 1
    assert [item["document_id"] for item in listed["documents"]] == [document["document_id"]]
    # The preview serves the stored bytes (reading it needs no export right).
    assert user_client.get(f"/api/documents/{document['document_id']}/preview/").content == text_bytes


def test_import_copies_and_leaves_the_storage_file(
    user_client: ApiClient, storage_folder: str, text_bytes: bytes
) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)

    user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=201)

    stored = user_client.get("/api/storage/download/", params={"path": f"{storage_folder}/{TEXT_FILE}"})
    assert stored.content == text_bytes


def test_importing_a_folder_takes_its_supported_files_and_skips_the_rest(
    user_client: ApiClient, storage_folder: str
) -> None:
    collection_id = new_collection(user_client)
    folder_id = storage_id(user_client, "", storage_folder)

    body = user_client.post(import_path(collection_id), json={"storage_file_ids": [folder_id]}, expect=201).json()

    assert {document["file_name"] for document in body["documents"]} == {TEXT_FILE, MARKDOWN_FILE}
    [skipped] = body["skipped"]
    assert skipped["reason"] == "unsupported_type"
    assert skipped["path"] == f"{storage_folder}/{UNSUPPORTED_FILE}"
    assert skipped["storage_file_id"] == storage_id(user_client, storage_folder, UNSUPPORTED_FILE)
    assert listed_documents(user_client, collection_id)["document_count"] == 2


def test_a_file_already_in_the_collection_is_refused_as_a_duplicate(
    user_client: ApiClient, storage_folder: str
) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)
    user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=201)

    response = user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=400)

    error = assert_error(response, 400, "nothing_to_import")
    assert [item["reason"] for item in error["context"]["skipped"]] == ["duplicate"]
    assert listed_documents(user_client, collection_id)["document_count"] == 1


def test_a_selection_of_unsupported_files_only_is_refused(user_client: ApiClient, storage_folder: str) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, UNSUPPORTED_FILE)

    response = user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=400)

    error = assert_error(response, 400, "nothing_to_import")
    assert [item["reason"] for item in error["context"]["skipped"]] == ["unsupported_type"]


def test_unknown_storage_id_is_404_and_imports_nothing(user_client: ApiClient, storage_folder: str) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)

    user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id, MISSING_ID]}, expect=404)

    assert listed_documents(user_client, collection_id)["document_count"] == 0


def test_unknown_collection_is_404(user_client: ApiClient, storage_folder: str) -> None:
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)

    user_client.post(import_path(MISSING_ID), json={"storage_file_ids": [file_id]}, expect=404)


# (body, the field the refusal names: an id's position for a bad id, its code)
@pytest.mark.parametrize(
    ("body", "attr", "code"),
    [
        ({}, "storage_file_ids", "required"),
        ({"storage_file_ids": []}, "storage_file_ids", "empty"),
        ({"storage_file_ids": [0]}, "storage_file_ids.0", "min_value"),
        ({"storage_file_ids": ["a"]}, "storage_file_ids.0", "invalid"),
    ],
    ids=["missing", "empty", "zero-id", "not-an-id"],
)
def test_invalid_selection_is_400(user_client: ApiClient, body: dict, attr: str, code: str) -> None:
    collection_id = new_collection(user_client)

    response = user_client.post(import_path(collection_id), json=body, expect=400)

    assert_field_error(response, 400, attr, code)


def test_imported_document_is_indexed(
    user_client: ApiClient,
    mock_llm: MockLlmClient,
    quickstart: Quickstart,
    storage_folder: str,
    token: str,
) -> None:
    collection_id = new_collection(user_client)
    file_id = storage_id(user_client, storage_folder, TEXT_FILE)
    user_client.post(import_path(collection_id), json={"storage_file_ids": [file_id]}, expect=201)
    # The RAG is created after the import: that creates the document configs.
    rag_id = create_naive_rag(user_client, collection_id, quickstart.embedding_config_id)
    [config_id] = document_config_ids(user_client, rag_id).values()
    set_chunking(user_client, rag_id, config_id, "character", 500, 50)

    detail, embedding_calls = index_naive_rag(user_client, mock_llm, rag_id, [config_id])

    assert detail["rag_status"] == "completed", detail
    assert any(token in chunk["text"] for chunk in indexed_chunks(user_client, config_id))
    assert any(token in str(call["body"]["input"]) for call in embedding_calls)
