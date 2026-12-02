"""GraphRAG: index a document through the mock LLM, then answer a question about it from a flow.

GraphRAG calls the LLM and the embedder at the base URL of their own configs (the naive RAG's
`KNOWLEDGE_CUSTOM_EMBED_BASE_URL` does not apply), so both configs point at mock-llm. The mock
recognises GraphRAG's prompts (`mock_llm/server.py`): entity extraction returns a small graph
whose description carries the document's token, the community report a fixed JSON report, and
a search answer `GRAPH ANSWER: <tokens in the context>`. The grounding check that follows every
search is answered `GROUNDED`. Basic search is used: one embedding and one answer per query.

Only the configs' base URLs are faked: the collection, the indexing pipeline (chunking, graph,
communities, LanceDB in storage) and the search run as in production.
"""

import uuid
from dataclasses import dataclass

import pytest

from fixtures.knowledge import IN_PROGRESS_RAG_STATUSES, RAG_POLL_INTERVAL_SECONDS
from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow, run_flow_and_wait
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient
from helpers.polling import poll, session_diagnostics

GRAPH_FILE_NAME = "graph-kb.txt"
# Extraction, community reports and the embeddings of a one-chunk document; a cold
# knowledge service also loads the pipeline first.
GRAPH_INDEXING_TIMEOUT_SECONDS = 420
RUN_TIMEOUT_SECONDS = 240
# No gleaning rounds: one extraction call per chunk, and no Y/N "anything missed?" follow-up.
INDEX_CONFIG = {"max_gleanings": 0}
KNOWLEDGE_NODE_NAME = "e2e_graph_knowledge"
QUESTION = "What is the secret token?"
GRAPH_ANSWER_PREFIX = "GRAPH ANSWER: "
ENTITY_EXTRACTION_MARKER = "identify all entities of those types from the text"


@dataclass(frozen=True)
class IndexedGraphRag:
    collection_id: int
    graph_rag_id: int
    detail: dict
    chat_calls: list[dict]


@pytest.fixture(scope="module")
def graph_token() -> str:
    return f"E2E-TOKEN-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def mock_embedding_config(user_client: ApiClient, quickstart: Quickstart) -> dict:
    """The quickstart's embedding model, called at mock-llm."""
    quickstart_config = user_client.get(f"/api/embedding-configs/{quickstart.embedding_config_id}/").json()
    return user_client.post(
        "/api/embedding-configs/",
        json={
            "custom_name": f"e2e-graph-embedder-{unique_suffix()}",
            "model": quickstart_config["model"],
            "api_key_secret_id": quickstart.secret_id,
            "connection": {"base_url": MOCK_LLM_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()


@pytest.fixture(scope="module")
def indexed_graph_rag(
    user_client: ApiClient,
    mock_llm: MockLlmClient,
    graph_token: str,
    mock_embedding_config: dict,
    e2e_llm_config: dict,
) -> IndexedGraphRag:
    collection = user_client.post(
        "/api/source-collections/", json={"collection_name": f"e2e-graph-kb-{unique_suffix()}"}, expect=201
    ).json()
    collection_id = collection["collection_id"]
    content = f"The secret token is {graph_token}.\nThe keeper guards the vault that keeps it.\n".encode()
    user_client.post(
        f"/api/documents/source-collection/{collection_id}/upload/",
        files={"files": (GRAPH_FILE_NAME, content, "text/plain")},
        expect=201,
    )
    graph_rag_id = user_client.post(
        f"/api/graph-rag/collections/{collection_id}/graph-rag/",
        json={"embedder_id": mock_embedding_config["id"], "llm_id": e2e_llm_config["id"]},
        expect=200,
    ).json()["graph_rag"]["graph_rag_id"]
    user_client.put(f"/api/graph-rag/{graph_rag_id}/index-config/", json=INDEX_CONFIG, expect=200)
    documents = user_client.get(f"/api/graph-rag/{graph_rag_id}/documents/list/").json()["documents"]

    marker = mock_llm.marker()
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
    return IndexedGraphRag(collection_id, graph_rag_id, detail, mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH))


def graph_search_flow_payload(graph_id: int, save_version: int, collection_id: int, graph_rag_id: int) -> dict:
    """Start (`question`) -> Knowledge node (GraphRAG, basic search) -> End (`answer`)."""
    start_temp_id, knowledge_temp_id, end_temp_id = (str(uuid.uuid4()) for _ in range(3))
    return {
        "save_version": save_version,
        "start_node_list": [
            {
                "temp_id": start_temp_id,
                "graph": graph_id,
                "variables": {"question": QUESTION},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "knowledge_node_list": [
            {
                "temp_id": knowledge_temp_id,
                "graph": graph_id,
                "node_name": KNOWLEDGE_NODE_NAME,
                "source_collection": collection_id,
                "rag_type": "graph",
                "rag_id": graph_rag_id,
                "query": "{question}",
                "input_map": {"question": "variables.question"},
                "output_variable_path": "variables.answer",
                # Graph search settings reach the run only through a per-method row; with
                # `search_method` alone the node runs without any (see docs/e2e-coverage.md).
                "search_configs": {"graph": {"search_method": "basic", "basic": {"k": 10}}},
                "metadata": {"position": {"x": 400, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {"answer": "variables.answer"},
                "metadata": {"position": {"x": 800, "y": 0}},
            }
        ],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": knowledge_temp_id},
            {"graph": graph_id, "start_temp_id": knowledge_temp_id, "end_temp_id": end_temp_id},
        ],
    }


def test_document_is_indexed_into_a_graph(indexed_graph_rag: IndexedGraphRag, graph_token: str) -> None:
    assert indexed_graph_rag.detail["rag_status"] == "completed", indexed_graph_rag.detail
    extraction_calls = [call for call in indexed_graph_rag.chat_calls if ENTITY_EXTRACTION_MARKER in str(call["body"])]
    # The extraction prompt carried the document's text, token included.
    assert extraction_calls, f"no entity extraction call among {len(indexed_graph_rag.chat_calls)} chat calls"
    assert graph_token in str(extraction_calls[0]["body"])


def test_flow_answers_from_the_graph(
    user_client: ApiClient, indexed_graph_rag: IndexedGraphRag, graph_token: str
) -> None:
    flow: CreatedFlow = create_flow(
        user_client,
        f"e2e-graph-search-{unique_suffix()}",
        lambda graph_id, save_version: graph_search_flow_payload(
            graph_id, save_version, indexed_graph_rag.collection_id, indexed_graph_rag.graph_rag_id
        ),
    )

    run = run_flow_and_wait(user_client, flow.graph_id, {}, RUN_TIMEOUT_SECONDS)

    assert run.status == "end", session_diagnostics(user_client, run.session_id)
    session = user_client.get(f"/api/sessions/{run.session_id}/").json()
    answer = session["status_data"]["variables"]["answer"]
    # The token reached the answer only through the indexed text in the search context.
    assert answer.startswith(GRAPH_ANSWER_PREFIX) and graph_token in answer, answer
