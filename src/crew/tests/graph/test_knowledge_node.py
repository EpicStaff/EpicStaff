import asyncio
import re
from unittest.mock import MagicMock

import httpx
import pytest

from foundation.transport.http import (
    ClientConflictError,
    ClientConnectionError,
    ClientNotFoundError,
    ClientRateLimitError,
    ClientServerError,
    ClientTimeoutError,
)
from services.graph.events import StopEvent
from services.graph.exceptions import KnowledgeSearchError, StopSession
from services.graph.nodes.knowledge_node import KnowledgeNode
from services.knowledge_search_service import KnowledgeSearchService
from src.shared.flow_templates import RefusedPlaceholderError
from src.shared.models import (
    FoundChunk,
    GraphRagBasicSearchParams,
    GraphRagSearchConfig,
    NaiveRagSearchConfig,
    SearchOutcome,
    SearchUsage,
)


class FakeKnowledgeClient:
    """Stand-in for `clients.KnowledgeClient`: returns `search_result`, makes no HTTP calls."""

    search_result: list[FoundChunk] | str = [
        FoundChunk(
            order=0, similarity=0.9, text="chunk text", source="doc.txt", document_id=11
        )
    ]

    search_usage: SearchUsage = SearchUsage()

    async def search_with_usage(self, **kwargs):
        return SearchOutcome(result=self.search_result, usage=self.search_usage)


def make_service(knowledge_client=None) -> KnowledgeSearchService:
    return KnowledgeSearchService(
        redis_service=MagicMock(), knowledge_client=knowledge_client or FakeKnowledgeClient()
    )


def make_node(
    knowledge_search_service: KnowledgeSearchService,
    rag_type_id: str = "naive:2",
    rag_search_config=None,
    continue_on_search_error: bool = False,
) -> KnowledgeNode:
    return KnowledgeNode(
        session_id=1,
        node_name="knowledge_1",
        stop_event=StopEvent(),
        input_map={},
        output_variable_path=None,
        collection_id=5,
        rag_type_id=rag_type_id,
        query="hello world",
        rag_search_config=rag_search_config or NaiveRagSearchConfig(),
        knowledge_search_service=knowledge_search_service,
        continue_on_search_error=continue_on_search_error,
    )


def test_execute_emits_naive_extracted_chunks_message_shape():
    service = make_service()
    writer = MagicMock()

    asyncio.run(
        make_node(service).execute(state={}, writer=writer, execution_order=3, input_={})
    )

    writer.assert_called_once()
    graph_message = writer.call_args[0][0]
    assert graph_message.session_id == 1
    assert graph_message.name == "knowledge_1"
    assert graph_message.execution_order == 3
    assert graph_message.message_data == {
        "message_type": "extracted_chunks",
        "rag_type": "naive",
        "collection_id": 5,
        "rag_id": 2,
        "retrieved_chunks": 1,
        "knowledge_query": "hello world",
        "rag_search_config": {
            "rag_strategy": "naive",
            "search_limit": 3,
            "similarity_threshold": 0.2,
        },
        "chunks": [
            {
                "order": 0,
                "similarity": 0.9,
                "text": "chunk text",
                "source": "doc.txt",
                "document_id": 11,
            }
        ],
        "answer": None,
        "token_usage": {},
    }


@pytest.mark.parametrize("answer", ["graph answer", ""])
def test_execute_emits_graph_extracted_chunks_message_shape(monkeypatch, answer):
    monkeypatch.setattr(FakeKnowledgeClient, "search_result", answer)
    service = make_service()
    node = make_node(
        service,
        rag_type_id="graph:7",
        rag_search_config=GraphRagSearchConfig(
            search_params=GraphRagBasicSearchParams()
        ),
    )
    writer = MagicMock()

    asyncio.run(node.execute(state={}, writer=writer, execution_order=3, input_={}))

    message_data = writer.call_args[0][0].message_data
    rag_search_config = message_data.pop("rag_search_config")
    assert rag_search_config["rag_strategy"] == "graph"
    assert rag_search_config["method"] == "basic"
    assert message_data == {
        "message_type": "extracted_chunks",
        "rag_type": "graph",
        "collection_id": 5,
        "rag_id": 7,
        "retrieved_chunks": 0,
        "knowledge_query": "hello world",
        "chunks": [],
        "answer": answer,
        "token_usage": {},
    }


def test_execute_forwards_extra_headers_and_connections_to_the_search():
    received = {}

    class CapturingKnowledgeClient(FakeKnowledgeClient):
        async def search_with_usage(self, **kwargs):
            received.update(kwargs)
            return SearchOutcome(result=[])

    node = KnowledgeNode(
        session_id=1,
        node_name="knowledge_1",
        stop_event=StopEvent(),
        input_map={},
        output_variable_path=None,
        collection_id=5,
        rag_type_id="graph:7",
        query="hello world",
        rag_search_config=GraphRagSearchConfig(search_params=GraphRagBasicSearchParams()),
        knowledge_search_service=make_service(CapturingKnowledgeClient()),
        embedder_extra_headers={"X-Emb": "emb-resolved"},
        llm_extra_headers={"X-Llm": "llm-resolved"},
        embedder_connection={"api_base": "http://emb-gateway/v1"},
        embedder_parameters={"dimensions": 256},
        llm_connection={"aws_region_name": "eu-west-1"},
        llm_parameters={"temperature": 0.1},
        embedder_main_secret_argument="oci_key",
        llm_main_secret_argument="oci_key",
    )

    asyncio.run(node.execute(state={}, writer=MagicMock(), execution_order=1, input_={}))

    assert received["embedding_main_secret_argument"] == "oci_key"
    assert received["llm_main_secret_argument"] == "oci_key"

    assert received["embedding_extra_headers"] == {"X-Emb": "emb-resolved"}
    assert received["llm_extra_headers"] == {"X-Llm": "llm-resolved"}
    assert received["embedding_connection"] == {"api_base": "http://emb-gateway/v1"}
    assert received["embedding_parameters"] == {"dimensions": 256}
    assert received["llm_connection"] == {"aws_region_name": "eu-west-1"}
    assert received["llm_parameters"] == {"temperature": 0.1}


def test_execute_adds_search_embedding_usage_to_the_message_token_usage(monkeypatch):
    monkeypatch.setattr(
        FakeKnowledgeClient,
        "search_usage",
        SearchUsage(embedding_tokens=12, embedding_cost_usd=0.0002),
    )
    writer = MagicMock()

    asyncio.run(
        make_node(make_service()).execute(
            state={}, writer=writer, execution_order=3, input_={}
        )
    )

    message_data = writer.call_args[0][0].message_data
    assert message_data["token_usage"] == {
        "prompt_tokens": 12,
        "completion_tokens": 0,
        "total_tokens": 12,
        "total_cost_usd": 0.0002,
    }


def test_execute_adds_graph_search_llm_usage_to_the_message_token_usage(monkeypatch):
    monkeypatch.setattr(
        FakeKnowledgeClient,
        "search_usage",
        SearchUsage(
            embedding_tokens=10,
            embedding_cost_usd=0.0001,
            llm_input_tokens=100,
            llm_output_tokens=20,
            llm_cost_usd=0.003,
        ),
    )
    writer = MagicMock()

    asyncio.run(
        make_node(make_service()).execute(
            state={}, writer=writer, execution_order=3, input_={}
        )
    )

    token_usage = writer.call_args[0][0].message_data["token_usage"]
    assert token_usage["prompt_tokens"] == 110
    assert token_usage["completion_tokens"] == 20
    assert token_usage["total_tokens"] == 130
    assert token_usage["total_cost_usd"] == 0.0031


def test_search_usage_with_unknown_llm_cost_counts_it_as_zero():
    usage = SearchUsage(llm_input_tokens=5, llm_output_tokens=3, llm_cost_usd=None)

    assert usage.to_token_usage() == {
        "prompt_tokens": 5,
        "completion_tokens": 3,
        "total_tokens": 8,
        "total_cost_usd": 0.0,
    }


def test_empty_search_usage_has_no_token_usage():
    assert SearchUsage().to_token_usage() == {}


def search_query(query_template: str, input_: dict) -> str:
    """Run the node with `query_template` and return the query sent to the knowledge service."""
    received = {}

    class CapturingKnowledgeClient(FakeKnowledgeClient):
        async def search_with_usage(self, **kwargs):
            received.update(kwargs)
            return SearchOutcome(result=[])

    node = make_node(make_service(CapturingKnowledgeClient()))
    node.query_template = query_template

    asyncio.run(node.execute(state={}, writer=MagicMock(), execution_order=1, input_=input_))

    return received["query"]


@pytest.mark.parametrize(
    ("query_template", "expected_query"),
    [
        ("Docs about {topic}", "Docs about cats"),
        ("Docs about {topic} and {missing}", "Docs about cats and {missing}"),
        ("Docs {{literal}} about {topic}", "Docs {literal} about cats"),
        ('Docs like {"a": 1} about {topic}', 'Docs like {"a": 1} about {topic}'),
        ("Docs about {topic.upper}", "Docs about {topic.upper}"),
        ("Docs about {q[text]}", "Docs about dogs"),
    ],
    ids=[
        "plain",
        "missing-left-as-written",
        "escaped-braces",
        "json-example-verbatim",
        "attribute-of-text-left-as-written",
        "key-path",
    ],
)
def test_query_is_rendered_from_the_input(query_template, expected_query):
    query = search_query(query_template, {"topic": "cats", "q": {"text": "dogs"}})

    assert query == expected_query


class RecordingKnowledgeSearchService:
    def __init__(self):
        self.searches = []

    async def search_knowledges(self, **kwargs):
        self.searches.append(kwargs)
        return []


def test_refused_query_placeholder_fails_before_any_search():
    service = RecordingKnowledgeSearchService()
    node = make_node(service)
    node.query_template = "Docs about {q._x}"

    with pytest.raises(RefusedPlaceholderError):
        asyncio.run(
            node.execute(state={}, writer=MagicMock(), execution_order=1, input_={"q": {"_x": "x"}})
        )

    assert service.searches == []


def test_search_timeout_fails_the_node_with_a_knowledge_search_error():
    class TimingOutKnowledgeClient(FakeKnowledgeClient):
        async def search_with_usage(self, **kwargs):
            raise ClientTimeoutError

    node = make_node(make_service(TimingOutKnowledgeClient()))

    with pytest.raises(KnowledgeSearchError, match="Knowledge search timeout for naive:2"):
        asyncio.run(node.execute(state={}, writer=MagicMock(), execution_order=1, input_={}))


RAW_RESPONSE_BODY = "embedding model broken: api_key=sk-raw-secret at http://internal-host"


def status_error(error_class, status_code: int):
    return error_class(
        RAW_RESPONSE_BODY,
        response=httpx.Response(status_code, text=RAW_RESPONSE_BODY),
    )


def server_error() -> ClientServerError:
    return status_error(ClientServerError, 500)


class FailingKnowledgeClient(FakeKnowledgeClient):
    """Stand-in for a knowledge service that answers every search with `error`."""

    def __init__(self, error: Exception):
        self.error = error

    async def search_with_usage(self, **kwargs):
        raise self.error


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (
            server_error(),
            "the knowledge service could not run the search, "
            "for example because the embedding model failed",
        ),
        (
            ClientConnectionError("unreachable"),
            "the knowledge service is unavailable, busy or did not answer in time",
        ),
        (
            ClientTimeoutError(),
            "the knowledge service is unavailable, busy or did not answer in time",
        ),
        (
            status_error(ClientRateLimitError, 429),
            "the knowledge service is unavailable, busy or did not answer in time",
        ),
        (
            status_error(ClientConflictError, 409),
            r"the knowledge base is not ready yet \(not indexed or still processing\)",
        ),
    ],
    ids=["server-error", "unreachable", "timeout", "busy", "rag-not-ready"],
)
def test_failed_search_with_continue_on_search_error_outputs_a_note_and_reports_its_cause(
    error, cause
):
    node = make_node(
        make_service(FailingKnowledgeClient(error)), continue_on_search_error=True
    )
    writer = MagicMock()

    output = asyncio.run(node.execute(state={}, writer=writer, execution_order=3, input_={}))

    assert output == "Knowledge search is temporarily unavailable, so no results were retrieved."
    writer.assert_called_once()
    graph_message = writer.call_args[0][0]
    assert (graph_message.session_id, graph_message.name, graph_message.execution_order) == (
        1,
        "knowledge_1",
        3,
    )
    message_data = dict(graph_message.message_data)
    error_text = message_data.pop("error")
    assert re.fullmatch(
        rf"Knowledge search failed: {cause} \(reference: [0-9a-f]{{12}}\)", error_text
    )
    assert message_data == {
        "message_type": "extracted_chunks",
        "rag_type": "naive",
        "collection_id": 5,
        "rag_id": 2,
        "retrieved_chunks": 0,
        "knowledge_query": "hello world",
        "rag_search_config": {
            "rag_strategy": "naive",
            "search_limit": 3,
            "similarity_threshold": 0.2,
        },
        "chunks": [],
        "answer": None,
        "token_usage": {},
    }
    assert "sk-raw-secret" not in str(graph_message.message_data)


@pytest.mark.parametrize(
    ("continue_on_search_error", "error"),
    [(False, server_error()), (True, status_error(ClientNotFoundError, 404))],
    ids=["switched-off", "switched-on-rag-not-found"],
)
def test_failed_search_fails_the_node(continue_on_search_error, error):
    writer = MagicMock()
    node = make_node(
        make_service(FailingKnowledgeClient(error)),
        continue_on_search_error=continue_on_search_error,
    )

    with pytest.raises(KnowledgeSearchError):
        asyncio.run(node.execute(state={}, writer=writer, execution_order=1, input_={}))

    writer.assert_not_called()


def test_continue_on_search_error_does_not_skip_a_bad_rag_id():
    node = make_node(make_service(), rag_type_id="naive:not-a-number", continue_on_search_error=True)

    with pytest.raises(KnowledgeSearchError, match="Invalid rag_type_id format"):
        asyncio.run(node.execute(state={}, writer=MagicMock(), execution_order=1, input_={}))


def test_continue_on_search_error_does_not_skip_a_stopped_session():
    writer = MagicMock()
    node = make_node(
        make_service(FailingKnowledgeClient(server_error())), continue_on_search_error=True
    )
    node.stop_event.set()

    with pytest.raises(StopSession):
        asyncio.run(node.execute(state={}, writer=writer, execution_order=1, input_={}))

    writer.assert_not_called()
