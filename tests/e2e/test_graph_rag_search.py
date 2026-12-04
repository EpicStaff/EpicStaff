"""GraphRAG beyond basic search: local and global search from a knowledge node, and the graph's data.

`test_graph_rag.py` covers indexing and basic search. Here the same kind of collection (shared
session fixture `indexed_graph_collection`, the mock LLM answering GraphRAG's prompts) is searched
with the other methods a Knowledge node can use, each with its own per-method settings row:

- local search starts from the entities matching the query: the search prompt's context holds the
  extracted entities and relationships, and the answer comes from one LLM call;
- global search reads the community reports instead: a map call per batch of reports (the mock
  answers with the token found in the report) and a reduce call over the map's points, so the
  token reaches the answer only through the community report.

DRIFT search is not covered: it needs a primer step with its own structured replies (follow-up
actions and scores) that the mock does not produce, and a tiny one-community graph exercises none
of its traversal.

The graph's tables, entity detail and visualization data (what the UI's Data Tables and Graph
Visualization tabs read) are checked through the API.
"""

import pytest

from fixtures.graph_rag import GraphCollection
from helpers.api import ApiClient
from helpers.graph_rag import (
    GLOBAL_MAP_MARKER,
    GLOBAL_REDUCE_MARKER,
    GLOBAL_SEARCH,
    GRAPH_ANSWER_PREFIX,
    GRAPH_MAP_PREFIX,
    LOCAL_SEARCH,
    calls_with,
    graph_knowledge_flow_payload,
    run_graph_search,
)
from helpers.bootstrap import unique_suffix
from helpers.mock_llm import MockLlmClient

ENTITY_TITLES = {"E2E VAULT", "E2E KEEPER"}
GROUNDING_MARKER = "strict grounding verifier"
SEARCH_ANSWER_MARKER = "responding to questions about data in the tables provided"


def answer_calls(calls: list[dict]) -> list[dict]:
    """The calls that produced a basic or local search answer (not the map step, not the grounding check)."""
    return [
        call
        for call in calls_with(calls, SEARCH_ANSWER_MARKER)
        if GROUNDING_MARKER not in str(call["body"]) and GLOBAL_MAP_MARKER not in str(call["body"])
    ]


def test_local_search_answers_from_the_entities_and_their_text(
    user_client: ApiClient, mock_llm: MockLlmClient, indexed_graph_collection: GraphCollection
) -> None:
    run = run_graph_search(
        user_client,
        mock_llm,
        indexed_graph_collection.collection_id,
        indexed_graph_collection.graph_rag_id,
        LOCAL_SEARCH,
        "e2e-graph-local",
    )

    assert run.answer.startswith(GRAPH_ANSWER_PREFIX) and indexed_graph_collection.token in run.answer, run.answer
    search_calls = answer_calls(run.chat_calls)
    assert search_calls, [str(call["body"])[:200] for call in run.chat_calls]
    # Local search puts the entities it matched into the prompt; basic search holds only text units.
    assert all(title in str(search_calls[0]["body"]) for title in ENTITY_TITLES), search_calls[0]["body"]
    assert calls_with(run.chat_calls, GLOBAL_MAP_MARKER) == []


def test_global_search_maps_the_community_reports_and_reduces_the_points(
    user_client: ApiClient, mock_llm: MockLlmClient, indexed_graph_collection: GraphCollection
) -> None:
    token = indexed_graph_collection.token

    run = run_graph_search(
        user_client,
        mock_llm,
        indexed_graph_collection.collection_id,
        indexed_graph_collection.graph_rag_id,
        GLOBAL_SEARCH,
        "e2e-graph-global",
    )

    assert run.answer.startswith(GRAPH_ANSWER_PREFIX) and token in run.answer, run.answer
    map_calls = calls_with(run.chat_calls, GLOBAL_MAP_MARKER)
    reduce_calls = calls_with(run.chat_calls, GLOBAL_REDUCE_MARKER)
    assert map_calls and reduce_calls, [str(call["body"])[:200] for call in run.chat_calls]
    # The map step read the community report, which carries the token from the entity description.
    assert all(token in str(call["body"]) for call in map_calls)
    # The reduce step got the map's points, and its answer is built from them.
    assert all(f"{GRAPH_MAP_PREFIX}{token}" in str(call["body"]) for call in reduce_calls)
    assert run.chat_calls.index(map_calls[0]) < run.chat_calls.index(reduce_calls[0])
    assert answer_calls(run.chat_calls) == []


def save_refused(client: ApiClient, collection: GraphCollection, graph_search: dict):
    """Save a flow whose Knowledge node carries `graph_search`; the save is refused."""
    created = client.post("/api/graphs/", json={"name": f"e2e-graph-bad-{unique_suffix()}"}, expect=201).json()
    payload = graph_knowledge_flow_payload(
        created["id"], created["save_version"], collection.collection_id, collection.graph_rag_id, graph_search
    )
    return client.post(f"/api/graphs/{created['id']}/save/", json=payload, expect=400)


def test_search_settings_that_break_a_rule_are_refused_when_the_flow_is_saved(
    user_client: ApiClient, indexed_graph_collection: GraphCollection
) -> None:
    broken = {"search_method": "local", "local": {"text_unit_prop": 0.8, "community_prop": 0.5}}

    response = save_refused(user_client, indexed_graph_collection, broken)

    assert "must not exceed" in response.text


def test_unknown_search_method_is_refused_when_the_flow_is_saved(
    user_client: ApiClient, indexed_graph_collection: GraphCollection
) -> None:
    response = save_refused(user_client, indexed_graph_collection, {"search_method": "fuzzy"})

    assert "search_method" in response.text


@pytest.fixture(scope="module")
def graph_path(indexed_graph_collection: GraphCollection) -> str:
    return f"/api/graph-rag/{indexed_graph_collection.graph_rag_id}"


def table_rows(client: ApiClient, graph_path: str, table: str, **params: object) -> dict:
    return client.get(f"{graph_path}/tables/{table}/", params=params).json()


def test_table_summary_counts_the_extracted_graph(user_client: ApiClient, graph_path: str) -> None:
    summary = user_client.get(f"{graph_path}/table-summary/").json()

    counts = {table["name"]: table["count"] for table in summary}
    assert all(set(table) == {"name", "label", "count"} for table in summary), summary
    assert counts["entities"] == len(ENTITY_TITLES)
    assert counts["relationships"] == 1
    assert counts["documents"] == 1
    assert counts["text_units"] == 1
    assert counts["communities"] >= 1 and counts["community_reports"] >= 1, counts


def test_entities_table_lists_the_extracted_entities(
    user_client: ApiClient, graph_path: str, indexed_graph_collection: GraphCollection
) -> None:
    body = table_rows(user_client, graph_path, "entities")

    assert body["columns"] == ["id", "title", "type", "description", "degree"]
    assert body["total"] == len(ENTITY_TITLES)
    by_title = {row["title"]: row for row in body["rows"]}
    assert set(by_title) == ENTITY_TITLES
    assert indexed_graph_collection.token in by_title["E2E VAULT"]["description"]
    assert by_title["E2E VAULT"]["degree"] == by_title["E2E KEEPER"]["degree"] == 1


def test_entities_table_search_filters_rows(user_client: ApiClient, graph_path: str) -> None:
    body = table_rows(user_client, graph_path, "entities", search="keeper")

    assert [row["title"] for row in body["rows"]] == ["E2E KEEPER"]
    assert body["total"] == 1


def test_community_report_carries_the_token(
    user_client: ApiClient, graph_path: str, indexed_graph_collection: GraphCollection
) -> None:
    body = table_rows(user_client, graph_path, "community_reports")

    assert any(indexed_graph_collection.token in row["summary"] for row in body["rows"]), body["rows"]


def test_visualization_returns_the_graph(user_client: ApiClient, graph_path: str) -> None:
    body = user_client.get(f"{graph_path}/visualization/").json()

    assert body["total_entities"] == len(ENTITY_TITLES) and body["total_relationships"] == 1
    assert {entity["title"] for entity in body["entities"]} == ENTITY_TITLES
    assert all(entity["community_ids"] for entity in body["entities"])
    [relationship] = body["relationships"]
    ends = {relationship["source"], relationship["target"]}
    # The edge joins the two entities, named by their ids or their titles.
    assert ends in ({entity["id"] for entity in body["entities"]}, {entity["title"] for entity in body["entities"]})


def test_entity_detail_gives_its_description(
    user_client: ApiClient, graph_path: str, indexed_graph_collection: GraphCollection
) -> None:
    entities = user_client.get(f"{graph_path}/visualization/").json()["entities"]
    [vault] = [entity for entity in entities if entity["title"] == "E2E VAULT"]

    detail = user_client.get(f"{graph_path}/entity/{vault['id']}/").json()

    assert indexed_graph_collection.token in detail["description"]


def test_graph_tables_of_another_rag_are_404(user_client: ApiClient) -> None:
    user_client.get("/api/graph-rag/2000000000/table-summary/", expect=404)
