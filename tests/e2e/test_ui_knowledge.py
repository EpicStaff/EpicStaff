"""Browser journeys for knowledge sources: build and index a collection, delete a collection.

The indexing journey goes through the whole create-collection dialog (name, upload, naive RAG
with the quickstart embedder, document selection, cost confirmation) and then checks through
the API that the uploaded text is in the collection's chunks. Embeddings come from mock-llm.
"""

import re

import pytest
from playwright.sync_api import Page, expect

from fixtures.llm import Quickstart
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

pytestmark = pytest.mark.ui

KNOWLEDGE_SOURCES_PATH = "/storage/knowledge-sources"
DOCUMENT_NAME = "ui-kb.txt"
# Indexing a one-chunk document on mock embeddings takes seconds; the budget covers a cold stack.
INDEXING_TIMEOUT_SECONDS = 240
INDEXING_POLL_INTERVAL_SECONDS = 1
# Any other status (completed, failed, partial, cancelled, outdated) is final.
IN_PROGRESS_RAG_STATUSES = frozenset({"new", "processing"})
# The collection page polls every 5 s.
PAGE_REFRESH_TIMEOUT_MILLISECONDS = 15_000


def find_collection(client: ApiClient, collection_name: str) -> dict:
    collections = page_results(client.get("/api/source-collections/", params={"limit": 1000}).json())
    [collection] = [found for found in collections if found["collection_name"] == collection_name]
    return client.get(f"/api/source-collections/{collection['collection_id']}/").json()


def indexing_finished(collection: dict) -> bool:
    """The collection has a RAG and none of its RAGs is still being indexed."""
    statuses = [rag["status"] for rag in collection["rag_configurations"]]
    return bool(statuses) and not IN_PROGRESS_RAG_STATUSES.intersection(statuses)


def test_collection_is_created_uploaded_and_indexed(
    editor_page: Page, user_client: ApiClient, quickstart: Quickstart
) -> None:
    page = editor_page
    collection_name = f"e2e-ui-kb-{unique_suffix()}"
    token = f"E2E-UI-TOKEN-{unique_suffix()}"
    embedder_name = user_client.get(f"/api/embedding-configs/{quickstart.embedding_config_id}/").json()["custom_name"]

    page.goto(KNOWLEDGE_SOURCES_PATH)
    page.get_by_role("button", name="Create collection").click()
    dialog = page.get_by_role("dialog")

    dialog.get_by_label("Collection Name").fill(collection_name)
    # "Choose files" opens a hidden file input; setting its files is what choosing them does.
    dialog.locator("input[type=file]").set_input_files(
        files=[{"name": DOCUMENT_NAME, "mimeType": "text/plain", "buffer": f"The UI token is {token}.\n".encode()}]
    )
    # "Next" is enabled once the uploaded file is accepted.
    expect(dialog.get_by_role("button", name="Next")).to_be_enabled()
    dialog.get_by_role("button", name="Next").click()

    dialog.get_by_role("button", name="Naive RAG").click()
    dialog.get_by_role("button", name=re.compile(r"^Embedder")).click()
    page.get_by_role("button", name=embedder_name, exact=True).click()
    dialog.get_by_role("button", name="Next").click()

    # "Select all files" selects only the rows already loaded.
    expect(dialog.get_by_role("checkbox", name=f"Select {DOCUMENT_NAME}")).to_be_visible()
    dialog.get_by_role("checkbox", name="Select all files").check()
    expect(dialog.get_by_role("button", name="Save & run indexing")).to_be_enabled()
    dialog.get_by_role("button", name="Save & run indexing").click()
    page.get_by_role("dialog", name="Confirm Indexing").get_by_role("button", name="Start Indexing").click()

    # The "Indexed" toast disappears after a few seconds, so the RAG status is the signal.
    collection = poll(
        lambda: find_collection(user_client, collection_name),
        indexing_finished,
        timeout=INDEXING_TIMEOUT_SECONDS,
        interval=INDEXING_POLL_INTERVAL_SECONDS,
        describe=f"collection {collection_name} to finish indexing",
    )
    [rag] = collection["rag_configurations"]
    assert (rag["rag_type"], rag["status"]) == ("naive", "completed")
    dialog.get_by_role("button", name="Close").click()
    expect(page.get_by_text("Completed", exact=True)).to_be_visible(timeout=PAGE_REFRESH_TIMEOUT_MILLISECONDS)
    configs = user_client.get(f"/api/naive-rag/{rag['rag_id']}/document-configs/").json()["configs"]
    chunks = [
        chunk
        for config in configs
        for chunk in page_results(
            user_client.get(
                "/api/naive-rag-document-chunks/",
                params={"naive_rag_document_config": config["naive_rag_document_id"]},
            ).json()
        )
    ]
    assert any(token in chunk["text"] for chunk in chunks), chunks


def test_collection_is_deleted(editor_page: Page, user_client: ApiClient) -> None:
    page = editor_page
    collection_name = f"e2e-ui-kb-delete-{unique_suffix()}"
    collection_id = user_client.post(
        "/api/source-collections/", json={"collection_name": collection_name}, expect=201
    ).json()["collection_id"]

    page.goto(KNOWLEDGE_SOURCES_PATH)
    page.get_by_text(collection_name, exact=True).first.click()
    page.get_by_role("button", name="More actions", exact=True).click()
    page.get_by_role("menuitem", name="Delete").click()
    page.get_by_role("dialog").get_by_role("button", name="Delete").click()

    expect(page.get_by_text(collection_name, exact=True)).to_have_count(0)
    user_client.get(f"/api/source-collections/{collection_id}/", expect=404)
