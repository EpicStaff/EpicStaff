"""Indexing estimate and actual usage: what an indexing run would cost, and what it did cost.

The estimate (`POST /api/process-rag-indexing/estimate/`) chunks the selected documents in memory
and counts the tokens the embedder would be sent, without storing anything. Its tokens come from
the tokenizer of the embedding model, so the tests check its shape, that it grows with the
content, that it adds up over documents, that unsaved chunking settings change it without being
stored, and that it refuses bad settings and GraphRAG.

The actual usage is stored on the RAG (`indexing_usage`: `last_run` and the running `total`). The
mock-llm reports one prompt token per whitespace-separated word of each embedded chunk, so the
embedding tokens of a run are exactly the words of the texts mock-llm was sent; the GraphRAG's
usage also counts its LLM tokens.
"""

from dataclasses import dataclass

import pytest

from fixtures.graph_rag import GraphCollection
from fixtures.llm import Quickstart
from helpers.api import ApiClient, assert_field_error
from helpers.knowledge import (
    NaiveCollection,
    create_naive_collection,
    index_naive_rag,
    read_document_config,
    set_chunking,
)
from helpers.mock_llm import MockLlmClient
from helpers.polling import poll

ESTIMATE_PATH = "/api/process-rag-indexing/estimate/"
SMALL_FILE = "small.txt"
LARGE_FILE = "large.txt"
SMALL_TEXT = "The small document keeps one short sentence."
LARGE_TEXT = " ".join(f"lorem{number}" for number in range(300))
CHUNK_SIZE = 500
CHUNK_OVERLAP = 50


def chunks_of(text: str, size: int, overlap: int) -> int:
    """The number of chunks the character chunker cuts from `text`: it strips the text first, and a text no
    longer than the overlap stays one chunk."""
    length = len(text.strip())
    return 1 if length <= overlap else len(range(0, length - overlap, size - overlap))


USAGE_TIMEOUT_SECONDS = 30


@dataclass(frozen=True)
class IndexedUsage:
    collection: NaiveCollection
    usage: dict
    embedding_calls: list[dict]


def read_usage(client: ApiClient, collection: NaiveCollection) -> dict:
    """The RAG's stored usage. The RAG's own detail endpoint leaves it out; the by-collection one has it."""
    return client.get(f"/api/naive-rag/collections/{collection.collection_id}/naive-rag/").json()["indexing_usage"]


def wait_for_new_run(client: ApiClient, collection: NaiveCollection, previous_completed_at: str | None) -> dict:
    """The usage once a run newer than `previous_completed_at` is recorded (stored just after the status)."""
    return poll(
        lambda: read_usage(client, collection),
        lambda usage: usage.get("last_run", {}).get("completed_at") not in (None, previous_completed_at),
        timeout=USAGE_TIMEOUT_SECONDS,
        interval=0.5,
        describe=f"the usage of RAG {collection.rag_id}'s run",
    )


@pytest.fixture(scope="module")
def estimate_collection(user_client: ApiClient, quickstart: Quickstart) -> NaiveCollection:
    """Two documents with character chunking; never indexed, so the estimate sees both as pending."""
    collection = create_naive_collection(
        user_client,
        quickstart.embedding_config_id,
        {SMALL_FILE: SMALL_TEXT.encode(), LARGE_FILE: LARGE_TEXT.encode()},
        name_prefix="e2e-estimate",
    )
    for config_id in collection.config_ids.values():
        set_chunking(user_client, collection.rag_id, config_id, "character", CHUNK_SIZE, CHUNK_OVERLAP)
    return collection


@pytest.fixture(scope="module")
def usage_collection(user_client: ApiClient, quickstart: Quickstart) -> NaiveCollection:
    collection = create_naive_collection(
        user_client,
        quickstart.embedding_config_id,
        {SMALL_FILE: SMALL_TEXT.encode(), LARGE_FILE: LARGE_TEXT.encode()},
        name_prefix="e2e-usage",
    )
    for config_id in collection.config_ids.values():
        set_chunking(user_client, collection.rag_id, config_id, "character", CHUNK_SIZE, CHUNK_OVERLAP)
    return collection


@pytest.fixture(scope="module")
def first_run(user_client: ApiClient, mock_llm: MockLlmClient, usage_collection: NaiveCollection) -> IndexedUsage:
    detail, calls = index_naive_rag(
        user_client, mock_llm, usage_collection.rag_id, list(usage_collection.config_ids.values())
    )
    assert detail["rag_status"] == "completed", detail
    return IndexedUsage(usage_collection, wait_for_new_run(user_client, usage_collection, None), calls)


@pytest.fixture(scope="module")
def second_run(
    user_client: ApiClient, mock_llm: MockLlmClient, usage_collection: NaiveCollection, first_run: IndexedUsage
) -> IndexedUsage:
    """Re-index only the small document after a settings change, which makes it outdated."""
    config_id = usage_collection.config_ids[SMALL_FILE]
    set_chunking(user_client, usage_collection.rag_id, config_id, "character", CHUNK_SIZE - 100, CHUNK_OVERLAP)
    detail, calls = index_naive_rag(user_client, mock_llm, usage_collection.rag_id, [config_id])
    assert detail["rag_status"] == "completed", detail
    previous = first_run.usage["last_run"]["completed_at"]
    return IndexedUsage(usage_collection, wait_for_new_run(user_client, usage_collection, previous), calls)


def estimate(client: ApiClient, collection: NaiveCollection, file_names: list[str], **extra: object) -> dict:
    return client.post(
        ESTIMATE_PATH,
        json={
            "rag_id": collection.rag_id,
            "rag_type": "naive",
            "document_config_ids": [collection.config_ids[name] for name in file_names],
            **extra,
        },
    ).json()


def words_sent(calls: list[dict]) -> int:
    """The prompt tokens the mock reported: one per whitespace-separated word of every input."""
    total = 0
    for call in calls:
        raw_input = call["body"]["input"]
        texts = raw_input if isinstance(raw_input, list) else [raw_input]
        total += sum(len(str(text).split()) for text in texts)
    return total


def test_estimate_has_the_documented_shape(user_client: ApiClient, estimate_collection: NaiveCollection) -> None:
    body = estimate(user_client, estimate_collection, [SMALL_FILE])

    assert set(body) == {"rag_type", "document_count", "chunk_count", "embedding"}, body
    assert body["rag_type"] == "naive"
    assert (body["document_count"], body["chunk_count"]) == (1, chunks_of(SMALL_TEXT, CHUNK_SIZE, CHUNK_OVERLAP))
    embedding = body["embedding"]
    assert set(embedding) == {"tokens", "exact", "cost_usd"}, embedding
    assert isinstance(embedding["tokens"], int) and embedding["tokens"] > 0
    assert isinstance(embedding["exact"], bool)
    assert embedding["cost_usd"] is None or embedding["cost_usd"] >= 0


def test_estimate_grows_with_the_content_and_adds_up(
    user_client: ApiClient, estimate_collection: NaiveCollection
) -> None:
    small = estimate(user_client, estimate_collection, [SMALL_FILE])
    large = estimate(user_client, estimate_collection, [LARGE_FILE])
    both = estimate(user_client, estimate_collection, [SMALL_FILE, LARGE_FILE])

    assert large["chunk_count"] == chunks_of(LARGE_TEXT, CHUNK_SIZE, CHUNK_OVERLAP) > small["chunk_count"]
    assert large["embedding"]["tokens"] > small["embedding"]["tokens"]
    assert both["document_count"] == 2
    assert both["chunk_count"] == small["chunk_count"] + large["chunk_count"]
    assert both["embedding"]["tokens"] == small["embedding"]["tokens"] + large["embedding"]["tokens"]
    if both["embedding"]["cost_usd"] is not None:
        expected_cost = small["embedding"]["cost_usd"] + large["embedding"]["cost_usd"]
        assert both["embedding"]["cost_usd"] == pytest.approx(expected_cost)


def test_estimate_with_unsaved_settings_changes_the_estimate_and_stores_nothing(
    user_client: ApiClient, estimate_collection: NaiveCollection
) -> None:
    config_id = estimate_collection.config_ids[LARGE_FILE]
    stored = estimate(user_client, estimate_collection, [LARGE_FILE])
    unsaved = {"document_config_id": config_id, "chunk_size": 1000, "chunk_overlap": 0}

    overridden = estimate(user_client, estimate_collection, [LARGE_FILE], document_configs=[unsaved])

    assert overridden["chunk_count"] == chunks_of(LARGE_TEXT, 1000, 0) < stored["chunk_count"]
    config = read_document_config(user_client, estimate_collection.rag_id, config_id)
    assert (config["chunk_size"], config["chunk_overlap"]) == (CHUNK_SIZE, CHUNK_OVERLAP)


def test_estimate_refuses_unsaved_settings_that_break_a_chunking_rule(
    user_client: ApiClient, estimate_collection: NaiveCollection
) -> None:
    config_id = estimate_collection.config_ids[LARGE_FILE]
    broken = {"document_config_id": config_id, "chunk_size": 100, "chunk_overlap": 100}

    response = user_client.post(
        ESTIMATE_PATH,
        json={
            "rag_id": estimate_collection.rag_id,
            "rag_type": "naive",
            "document_config_ids": [config_id],
            "document_configs": [broken],
        },
        expect=400,
    )

    assert_field_error(response, 400, "document_configs.0.chunk_overlap", "invalid_chunk_parameters")


def test_estimate_refuses_settings_for_a_document_that_is_not_selected(
    user_client: ApiClient, estimate_collection: NaiveCollection
) -> None:
    unselected = {"document_config_id": estimate_collection.config_ids[LARGE_FILE], "chunk_size": 1000}

    response = user_client.post(
        ESTIMATE_PATH,
        json={
            "rag_id": estimate_collection.rag_id,
            "rag_type": "naive",
            "document_config_ids": [estimate_collection.config_ids[SMALL_FILE]],
            "document_configs": [unselected],
        },
        expect=400,
    )

    assert "document_configs" in response.text


def test_estimate_is_not_available_for_graph_rag(
    user_client: ApiClient, indexed_graph_collection: GraphCollection
) -> None:
    response = user_client.post(
        ESTIMATE_PATH,
        json={"rag_id": indexed_graph_collection.graph_rag_id, "rag_type": "graph", "document_config_ids": [1]},
        expect=400,
    )

    assert_field_error(response, 400, "rag_type", "estimate_not_available")


def test_estimate_of_a_rag_that_does_not_exist_is_404(user_client: ApiClient) -> None:
    user_client.post(
        ESTIMATE_PATH,
        json={"rag_id": 2_000_000_000, "rag_type": "naive", "document_config_ids": [1]},
        expect=404,
    )


def test_nothing_is_stored_before_indexing(user_client: ApiClient, estimate_collection: NaiveCollection) -> None:
    assert read_usage(user_client, estimate_collection) == {}


def test_run_records_the_embedding_tokens_mock_llm_reported(first_run: IndexedUsage) -> None:
    usage = first_run.usage
    last_run = usage["last_run"]

    assert last_run["embedding_tokens"] == words_sent(first_run.embedding_calls) > 0
    # A naive RAG makes no LLM calls.
    assert last_run["llm_input_tokens"] is None and last_run["llm_output_tokens"] is None
    assert last_run["cost_usd"] is None or last_run["cost_usd"] > 0
    assert last_run["completed_at"]
    assert usage["total"]["embedding_tokens"] == last_run["embedding_tokens"]


def test_run_usage_matches_the_chunks_stored(
    user_client: ApiClient, first_run: IndexedUsage, usage_collection: NaiveCollection
) -> None:
    # One embedding call per chunk.
    detail = user_client.get(f"/api/naive-rag/{usage_collection.rag_id}/").json()
    by_file = {config["file_name"]: config for config in detail["document_configs"]}

    chunk_total = sum(config["total_chunks"] for config in by_file.values())
    assert len(first_run.embedding_calls) == chunk_total
    assert by_file[LARGE_FILE]["total_chunks"] == chunks_of(LARGE_TEXT, CHUNK_SIZE, CHUNK_OVERLAP)


def test_estimate_of_indexed_documents_is_empty(user_client: ApiClient, first_run: IndexedUsage) -> None:
    """Completed documents with unchanged settings are not indexed again, so they cost nothing."""
    body = estimate(user_client, first_run.collection, [SMALL_FILE, LARGE_FILE])

    assert (body["document_count"], body["chunk_count"], body["embedding"]["tokens"]) == (0, 0, 0)


def test_a_second_run_replaces_last_run_and_adds_to_the_total(
    first_run: IndexedUsage, second_run: IndexedUsage
) -> None:
    first = first_run.usage
    second = second_run.usage

    # Only the small document was indexed again.
    assert second["last_run"]["embedding_tokens"] == words_sent(second_run.embedding_calls)
    assert second["last_run"]["embedding_tokens"] < first["last_run"]["embedding_tokens"]
    assert second["total"]["embedding_tokens"] == (
        first["total"]["embedding_tokens"] + second["last_run"]["embedding_tokens"]
    )


def test_graph_rag_usage_counts_llm_tokens(indexed_graph_collection: GraphCollection, user_client: ApiClient) -> None:
    detail = poll(
        lambda: user_client.get(f"/api/graph-rag/{indexed_graph_collection.graph_rag_id}/").json(),
        lambda current: bool(current["indexing_usage"].get("last_run")),
        timeout=USAGE_TIMEOUT_SECONDS,
        interval=0.5,
        describe="the GraphRAG's run usage",
    )
    last_run = detail["indexing_usage"]["last_run"]

    assert last_run["embedding_tokens"] > 0
    assert last_run["llm_input_tokens"] > 0 and last_run["llm_output_tokens"] > 0
