"""Naive RAG building blocks shared by the chunker, indexing-usage and collection-import tests.

A collection with several documents and a naive RAG on top, per-document chunking settings,
the chunk preview, and one indexing run waited to its final status. `fixtures/knowledge.py`
keeps the single-document chain the older tests use; these helpers take any number of documents.
"""

import mimetypes
from dataclasses import dataclass

from fixtures.knowledge import (
    IN_PROGRESS_RAG_STATUSES,
    INDEXING_PICKUP_TIMEOUT_SECONDS,
    INDEXING_TIMEOUT_SECONDS,
    RAG_POLL_INTERVAL_SECONDS,
)
from helpers.api import ApiClient, page_results
from helpers.bootstrap import unique_suffix
from helpers.mock_llm import EMBEDDINGS_PATH, MockLlmClient
from helpers.polling import poll

CHUNK_PREVIEW_LIMIT = 500


@dataclass(frozen=True)
class NaiveCollection:
    """A collection, its naive RAG and the RAG's document configs by file name."""

    collection_id: int
    rag_id: int
    config_ids: dict[str, int]


def upload_documents(client: ApiClient, collection_id: int, documents: dict[str, bytes]) -> list[dict]:
    """Upload `documents` (file name -> bytes) to a collection in one request."""
    files = [
        ("files", (name, content, mimetypes.guess_type(name)[0] or "application/octet-stream"))
        for name, content in documents.items()
    ]
    return client.post(f"/api/documents/source-collection/{collection_id}/upload/", files=files, expect=201).json()[
        "documents"
    ]


def create_naive_rag(client: ApiClient, collection_id: int, embedder_id: int) -> int:
    """A naive RAG on the collection. Create it after the upload: that creates the document configs."""
    body = client.post(
        f"/api/naive-rag/collections/{collection_id}/naive-rag/", json={"embedder_id": embedder_id}
    ).json()
    return body["naive_rag"]["naive_rag_id"]


def document_config_ids(client: ApiClient, rag_id: int) -> dict[str, int]:
    configs = client.get(f"/api/naive-rag/{rag_id}/document-configs/").json()["configs"]
    return {config["file_name"]: config["naive_rag_document_id"] for config in configs}


def create_naive_collection(
    client: ApiClient, embedder_id: int, documents: dict[str, bytes], name_prefix: str = "e2e-naive"
) -> NaiveCollection:
    collection_id = client.post(
        "/api/source-collections/", json={"collection_name": f"{name_prefix}-{unique_suffix()}"}, expect=201
    ).json()["collection_id"]
    upload_documents(client, collection_id, documents)
    rag_id = create_naive_rag(client, collection_id, embedder_id)
    return NaiveCollection(collection_id, rag_id, document_config_ids(client, rag_id))


def document_config_path(rag_id: int, config_id: int) -> str:
    return f"/api/naive-rag/{rag_id}/document-configs/{config_id}/"


def read_document_config(client: ApiClient, rag_id: int, config_id: int) -> dict:
    return client.get(document_config_path(rag_id, config_id)).json()


def set_chunking(
    client: ApiClient,
    rag_id: int,
    config_id: int,
    strategy: str,
    size: int,
    overlap: int,
    additional_params: dict | None = None,
) -> dict:
    """Store chunking settings on a document config; returns the stored config."""
    body = {"chunk_strategy": strategy, "chunk_size": size, "chunk_overlap": overlap}
    if additional_params is not None:
        body["additional_params"] = additional_params
    return client.put(document_config_path(rag_id, config_id), json=body).json()["config"]


def preview_chunks(client: ApiClient, rag_id: int, config_id: int, config: dict) -> dict:
    """Chunk the document with the stored settings in `config` and read the preview.

    Returns the chunk list's body (`status`, `total_chunks`, `chunks`) with the chunks in
    document order and `chunk_count` from the chunking call added.
    """
    path = document_config_path(rag_id, config_id)
    done = client.post(
        f"{path}process-chunking/",
        json={
            "chunk_strategy": config["chunk_strategy"],
            "chunk_size": config["chunk_size"],
            "chunk_overlap": config["chunk_overlap"],
            "additional_params": config["additional_params"],
        },
    ).json()
    listing = client.get(f"{path}chunks/", params={"limit": CHUNK_PREVIEW_LIMIT}).json()
    listing["chunks"] = sorted(listing["chunks"], key=lambda chunk: chunk["chunk_index"])
    listing["chunk_count"] = done["chunk_count"]
    return listing


def index_naive_rag(
    client: ApiClient, mock_llm: MockLlmClient, rag_id: int, config_ids: list[int]
) -> tuple[dict, list[dict]]:
    """Index the given document configs and wait for a final RAG status.

    Returns the RAG's detail and the embedding calls mock-llm saw since the request.
    """

    def fetch_detail() -> dict:
        return client.get(f"/api/naive-rag/{rag_id}/").json()

    def embedding_call_count() -> str:
        count = len(mock_llm.calls_since(marker, EMBEDDINGS_PATH))
        return f"mock-llm embedding calls since the indexing request: {count}"

    initial_status = fetch_detail()["rag_status"]
    marker = mock_llm.marker()
    client.post(
        "/api/process-rag-indexing/",
        json={"rag_id": rag_id, "rag_type": "naive", "document_config_ids": config_ids},
        expect=202,
    )
    poll(
        fetch_detail,
        lambda detail: detail["rag_status"] != initial_status,
        timeout=INDEXING_PICKUP_TIMEOUT_SECONDS,
        interval=RAG_POLL_INTERVAL_SECONDS,
        describe=f"RAG {rag_id} to leave status {initial_status!r}: the indexing request was not picked up",
        diagnostics=embedding_call_count,
    )
    detail = poll(
        fetch_detail,
        lambda current: current["rag_status"] not in IN_PROGRESS_RAG_STATUSES,
        timeout=INDEXING_TIMEOUT_SECONDS,
        interval=RAG_POLL_INTERVAL_SECONDS,
        describe=f"RAG {rag_id} to finish indexing",
        diagnostics=embedding_call_count,
    )
    return detail, mock_llm.calls_since(marker, EMBEDDINGS_PATH)


def indexed_chunks(client: ApiClient, config_id: int) -> list[dict]:
    """The stored (indexed) chunks of one document config."""
    return page_results(
        client.get("/api/naive-rag-document-chunks/", params={"naive_rag_document_config": config_id}).json()
    )
