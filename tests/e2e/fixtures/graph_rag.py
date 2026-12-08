"""An indexed GraphRAG collection shared by the search and graph-view tests.

graph_search_token -> graph_search_embedding_config -> indexed_graph_collection

GraphRAG calls the LLM and the embedder at the base URL of their own configs, so both configs
point at mock-llm. The document carries a unique token; the mock's entity extraction puts it in
an entity description, the community report and every search answer (`mock_llm/server.py`).
Indexing is the slow part, so it runs once per session.
"""

import uuid
from dataclasses import dataclass

import pytest

from fixtures.knowledge import IN_PROGRESS_RAG_STATUSES, RAG_POLL_INTERVAL_SECONDS
from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.polling import poll

GRAPH_SEARCH_FILE_NAME = "graph-search-kb.txt"
# Extraction, community reports and the embeddings of a one-chunk document; a cold
# knowledge service also loads the pipeline first.
GRAPH_INDEXING_TIMEOUT_SECONDS = 420
# No gleaning rounds: one extraction call per chunk, and no "anything missed?" follow-up.
GRAPH_INDEX_CONFIG = {"max_gleanings": 0}


@dataclass(frozen=True)
class GraphCollection:
    collection_id: int
    collection_name: str
    graph_rag_id: int
    token: str
    detail: dict


@pytest.fixture(scope="session")
def graph_search_token() -> str:
    return f"E2E-TOKEN-{uuid.uuid4()}"


@pytest.fixture(scope="session")
def graph_search_embedding_config(user_client: ApiClient, quickstart: Quickstart) -> dict:
    """The quickstart's embedding model, called at mock-llm."""
    quickstart_config = user_client.get(f"/api/embedding-configs/{quickstart.embedding_config_id}/").json()
    return user_client.post(
        "/api/embedding-configs/",
        json={
            "custom_name": f"e2e-graph-search-embedder-{unique_suffix()}",
            "model": quickstart_config["model"],
            "api_key_secret_id": quickstart.secret_id,
            "connection": {"base_url": MOCK_LLM_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()


@pytest.fixture(scope="session")
def indexed_graph_collection(
    user_client: ApiClient, graph_search_token: str, graph_search_embedding_config: dict, e2e_llm_config: dict
) -> GraphCollection:
    collection_name = f"e2e-graph-search-kb-{unique_suffix()}"
    collection_id = user_client.post(
        "/api/source-collections/", json={"collection_name": collection_name}, expect=201
    ).json()["collection_id"]
    content = f"The secret token is {graph_search_token}.\nThe keeper guards the vault that keeps it.\n".encode()
    user_client.post(
        f"/api/documents/source-collection/{collection_id}/upload/",
        files={"files": (GRAPH_SEARCH_FILE_NAME, content, "text/plain")},
        expect=201,
    )
    graph_rag_id = user_client.post(
        f"/api/graph-rag/collections/{collection_id}/graph-rag/",
        json={"embedder_id": graph_search_embedding_config["id"], "llm_id": e2e_llm_config["id"]},
        expect=200,
    ).json()["graph_rag"]["graph_rag_id"]
    user_client.put(f"/api/graph-rag/{graph_rag_id}/index-config/", json=GRAPH_INDEX_CONFIG, expect=200)
    documents = user_client.get(f"/api/graph-rag/{graph_rag_id}/documents/list/").json()["documents"]
    user_client.post(
        "/api/process-rag-indexing/",
        json={
            "rag_id": graph_rag_id,
            "rag_type": "graph",
            "document_config_ids": [document["graph_rag_document_id"] for document in documents],
        },
        expect=202,
    )
    detail = poll(
        lambda: user_client.get(f"/api/graph-rag/{graph_rag_id}/").json(),
        lambda current: current["rag_status"] not in IN_PROGRESS_RAG_STATUSES,
        timeout=GRAPH_INDEXING_TIMEOUT_SECONDS,
        interval=RAG_POLL_INTERVAL_SECONDS,
        describe=f"GraphRAG {graph_rag_id} to finish indexing",
    )
    assert detail["rag_status"] == "completed", detail
    return GraphCollection(collection_id, collection_name, graph_rag_id, graph_search_token, detail)
