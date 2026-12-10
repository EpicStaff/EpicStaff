"""GraphRAG flows: a Knowledge node that searches an indexed GraphRAG with a chosen method.

The node's graph search settings reach the run only through a per-method row, so a method needs
at least one setting under its own key (`"basic": {"k": 10}`, `"local": {...}`, `"global": {...}`).
"""

import uuid
from dataclasses import dataclass

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import create_flow, run_flow_and_wait
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient
from helpers.polling import session_diagnostics

KNOWLEDGE_NODE_NAME = "e2e_graph_knowledge"
QUESTION = "What is the secret token?"
GRAPH_ANSWER_PREFIX = "GRAPH ANSWER: "
GRAPH_MAP_PREFIX = "GRAPH MAP: "
# Phrases of GraphRAG's global search prompts (the mock recognises the same ones).
GLOBAL_MAP_MARKER = "Generate a response consisting of a list of key points"
GLOBAL_REDUCE_MARKER = "synthesizing perspectives from multiple analysts"
RUN_TIMEOUT_SECONDS = 240

BASIC_SEARCH = {"search_method": "basic", "basic": {"k": 10}}
LOCAL_SEARCH = {"search_method": "local", "local": {"top_k_entities": 5}}
GLOBAL_SEARCH = {"search_method": "global", "global": {"map_max_length": 200}}


@dataclass(frozen=True)
class GraphSearchRun:
    answer: str
    chat_calls: list[dict]


def graph_knowledge_flow_payload(
    graph_id: int, save_version: int, collection_id: int, graph_rag_id: int, graph_search: dict
) -> dict:
    """Start (`question`) -> Knowledge node (GraphRAG, `graph_search` settings) -> End (`answer`)."""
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
                "search_configs": {"graph": graph_search},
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


def run_graph_search(
    client: ApiClient,
    mock_llm: MockLlmClient,
    collection_id: int,
    graph_rag_id: int,
    graph_search: dict,
    name_prefix: str,
) -> GraphSearchRun:
    """Run a one-node flow that searches the GraphRAG; return the answer and the chat calls it made."""
    flow = create_flow(
        client,
        f"{name_prefix}-{unique_suffix()}",
        lambda graph_id, save_version: graph_knowledge_flow_payload(
            graph_id, save_version, collection_id, graph_rag_id, graph_search
        ),
    )
    marker = mock_llm.marker()
    run = run_flow_and_wait(client, flow.graph_id, {}, RUN_TIMEOUT_SECONDS)
    assert run.status == "end", session_diagnostics(client, run.session_id)
    session = client.get(f"/api/sessions/{run.session_id}/").json()
    return GraphSearchRun(
        answer=session["status_data"]["variables"]["answer"],
        chat_calls=mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH),
    )


def calls_with(calls: list[dict], phrase: str) -> list[dict]:
    """The chat calls whose request holds `phrase`."""
    return [call for call in calls if phrase in str(call["body"])]
