"""Tests for GraphSearchOrchestrator.

Seams, all at external boundaries:
- FakeUoW / FakeGraphRagRepo — the database. The RAG's output storage is a real
  temporary directory, so the indexed-graph check reads real files.
- `_SEARCH_MAP` entries — graphrag's searchers call an LLM; the map holds direct
  references to them, so replacing the entries is the only way to run a fake searcher.
- `FakeDataReader` — graphrag's reader of the index tables from storage.
- `apply_grounding_guard` — judges the answer with a real LLM call; replaced with a
  pass-through so these tests cover the orchestrator, not the guard.
"""

import pandas
import pytest
from application.commands import RunSearch
from application.orchestrators.searching.strategies import graph_search
from application.orchestrators.searching.strategies.graph_search import (
    GraphSearchOrchestrator,
    SearchSpecification,
)
from domain.enums import GraphSearchMethodEnum
from domain.errors import (
    GraphNotIndexedError,
    GraphRagConfigNotFoundError,
    SecretDecryptError,
    UnsupportedError,
)
from domain.models import EmbeddingConfig, GraphPricingConfig, SearchUsage
from graphrag_llm.config import ModelConfig
from graphrag_llm.embedding import create_embedding
from infrastructure.graphrag import usage_metrics
from src.shared.models.knowledge_new import (
    GraphBasicSearchConfig,
    GraphDriftSearchConfig,
    GraphGlobalSearchConfig,
    GraphLocalSearchConfig,
)
from tests.orchestrators.conftest import CRYPTOGRAPHER, seal, sealed_marker
from tests.orchestrators.graph_output_fakes import FakeGraphRagRepo, FakeUoW, write_table

INDEX_TABLES = {
    name: pandas.DataFrame({"id": [index]})
    for index, name in enumerate(
        ["text_units", "communities", "community_reports", "relationships", "entities"]
    )
}
COVARIATES = pandas.DataFrame({"id": [99]})


def _fake_data_reader(tables: dict[str, pandas.DataFrame]):
    """A DataReader over the given tables; reading a missing one fails like graphrag does."""

    class FakeDataReader:
        def __init__(self, table_provider):
            pass

        def __getattr__(self, name):
            async def read():
                if name not in tables:
                    raise FileNotFoundError(f"{name}.parquet")
                return tables[name]

            return read

    return FakeDataReader


@pytest.fixture
def output_directory(tmp_path):
    """The output storage of a graph that has been indexed."""
    write_table(tmp_path, "entities", INDEX_TABLES["entities"])
    return tmp_path


@pytest.fixture
def repo(output_directory):
    return FakeGraphRagRepo(output_directory)


@pytest.fixture
def orchestrator(repo):
    return GraphSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER)


@pytest.fixture(autouse=True)
def bypass_grounding_guard(monkeypatch):
    async def pass_through_guard(query, response, context, config, method, rag_id):
        return response

    monkeypatch.setattr(graph_search, "apply_grounding_guard", pass_through_guard)


@pytest.fixture
def index_tables(monkeypatch):
    """The tables in the index storage; tests may add or remove entries."""
    tables = dict(INDEX_TABLES)
    monkeypatch.setattr(graph_search, "DataReader", _fake_data_reader(tables))
    return tables


@pytest.fixture
def searcher(monkeypatch):
    """Install a fake searcher for a method; returns the list of its calls."""

    def install(method: GraphSearchMethodEnum, answer="answer") -> list[dict]:
        calls = []

        async def fake_searcher(**kwargs):
            calls.append(kwargs)
            return answer, None

        real_spec = GraphSearchOrchestrator._SEARCH_MAP[method]
        monkeypatch.setitem(
            GraphSearchOrchestrator._SEARCH_MAP,
            method,
            SearchSpecification(
                searcher=fake_searcher,
                config_field=real_spec.config_field,
                config_model=real_spec.config_model,
                required_files=real_spec.required_files,
                optional_files=real_spec.optional_files,
                extra_kwargs=real_spec.extra_kwargs,
            ),
        )
        return calls

    return install


def _request(search_config, **overrides) -> RunSearch:
    return RunSearch(
        **{
            "rag_id": 42,
            "query": "what is the meaning?",
            "search_config": search_config,
            "embedding_api_key": seal("sk-emb"),
            "llm_api_key": seal("sk-llm"),
            **overrides,
        }
    )


ALL_GRAPH_TABLES = {"communities", "community_reports", "text_units", "relationships", "entities"}


@pytest.mark.parametrize(
    ("search_config", "applied_settings", "expected_tables", "expected_extra_kwargs"),
    [
        (
            GraphBasicSearchConfig(k=7, max_context_tokens=5000),
            ("basic_search", {"k": 7, "max_context_tokens": 5000}),
            {"text_units"},
            {"response_type": "Multiple Paragraphs"},
        ),
        (
            GraphLocalSearchConfig(top_k_entities=5, text_unit_prop=0.6, community_level=3),
            ("local_search", {"top_k_entities": 5, "text_unit_prop": 0.6}),
            ALL_GRAPH_TABLES,
            {"response_type": "Multiple Paragraphs", "community_level": 3},
        ),
        (
            GraphGlobalSearchConfig(
                max_context_tokens=8000,
                dynamic_search_max_level=4,
                dynamic_community_selection=True,
            ),
            ("global_search", {"max_context_tokens": 8000}),
            {"entities", "communities", "community_reports"},
            {
                "response_type": "Multiple Paragraphs",
                "community_level": 4,
                "dynamic_community_selection": True,
            },
        ),
        (
            GraphDriftSearchConfig(drift_k_followups=15, community_level=1),
            ("drift_search", {"drift_k_followups": 15}),
            ALL_GRAPH_TABLES,
            {"response_type": "Multiple Paragraphs", "community_level": 1},
        ),
    ],
    ids=["basic", "local", "global", "drift"],
)
async def test_search_runs_the_method_with_its_settings_tables_and_answer(
    orchestrator,
    repo,
    index_tables,
    searcher,
    search_config,
    applied_settings,
    expected_tables,
    expected_extra_kwargs,
):
    calls = searcher(search_config.method, answer="the answer")

    response = await orchestrator.execute(_request(search_config))

    assert response.result == "the answer"
    assert repo.requested_rag_ids == [42]
    (call,) = calls
    assert call["query"] == "what is the meaning?"
    config_field, settings = applied_settings
    method_config = getattr(call["config"], config_field)
    assert {name: getattr(method_config, name) for name in settings} == settings
    passed_tables = {name for name in INDEX_TABLES if name in call}
    assert passed_tables == expected_tables
    assert all(call[name] is index_tables[name] for name in expected_tables)
    assert {name: call[name] for name in expected_extra_kwargs} == expected_extra_kwargs


@pytest.mark.parametrize("has_covariates", [True, False], ids=["present", "absent"])
async def test_local_search_passes_covariates_only_when_the_index_has_them(
    orchestrator, index_tables, searcher, has_covariates
):
    if has_covariates:
        index_tables["covariates"] = COVARIATES
    calls = searcher(GraphSearchMethodEnum.LOCAL)

    await orchestrator.execute(_request(GraphLocalSearchConfig()))

    assert calls[0]["covariates"] is (COVARIATES if has_covariates else None)


async def test_missing_required_table_fails_the_search(orchestrator, index_tables, searcher):
    del index_tables["text_units"]
    calls = searcher(GraphSearchMethodEnum.BASIC)

    with pytest.raises(FileNotFoundError):
        await orchestrator.execute(_request(GraphBasicSearchConfig()))

    assert calls == []


@pytest.mark.parametrize(
    ("primer_folds", "drift_k_followups", "community_reports", "expected_folds"),
    [
        (5, 20, 10, 5),
        (5, 20, 3, 3),
        (5, 2, 10, 2),
        (5, 20, 0, 1),
    ],
    ids=["within-limits", "capped-by-reports", "capped-by-followups", "never-below-one"],
)
async def test_drift_primer_folds_never_exceed_the_usable_community_reports(
    orchestrator,
    index_tables,
    searcher,
    primer_folds,
    drift_k_followups,
    community_reports,
    expected_folds,
):
    """More folds than reports leaves empty folds, which makes the primer hallucinate."""
    index_tables["community_reports"] = pandas.DataFrame({"id": range(community_reports)})
    calls = searcher(GraphSearchMethodEnum.DRIFT)

    await orchestrator.execute(
        _request(
            GraphDriftSearchConfig(primer_folds=primer_folds, drift_k_followups=drift_k_followups)
        )
    )

    assert calls[0]["config"].drift_search.primer_folds == expected_folds


async def test_request_api_keys_are_used_for_the_models(orchestrator, index_tables, searcher):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await orchestrator.execute(_request(GraphBasicSearchConfig()))

    config = calls[0]["config"]
    assert config.embedding_models["default_embedding_model"].api_key == "sk-emb"
    assert config.completion_models["default_completion_model"].api_key == "sk-llm"


async def test_search_of_a_deleted_graph_rag_raises_not_found(index_tables, searcher):
    calls = searcher(GraphSearchMethodEnum.BASIC)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(None)), CRYPTOGRAPHER)

    with pytest.raises(GraphRagConfigNotFoundError):
        await orchestrator.execute(_request(GraphBasicSearchConfig()))

    assert calls == []


async def test_search_of_a_never_indexed_graph_raises_not_indexed(
    tmp_path, index_tables, searcher
):
    calls = searcher(GraphSearchMethodEnum.BASIC)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(tmp_path)), CRYPTOGRAPHER)

    with pytest.raises(GraphNotIndexedError):
        await orchestrator.execute(_request(GraphBasicSearchConfig()))

    assert calls == []


async def test_unsupported_method_raises_unsupported_error(orchestrator, index_tables):
    class UnknownSearchConfig:
        method = "nonexistent_method"

        def model_dump(self):
            return {}

    with pytest.raises(UnsupportedError):
        await orchestrator.execute(_request(UnknownSearchConfig()))


async def test_extra_headers_injected_into_both_graphrag_models(
    orchestrator, index_tables, searcher
):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await orchestrator.execute(
        _request(
            GraphBasicSearchConfig(),
            embedding_extra_headers={"X-Emb": sealed_marker("emb-resolved")},
            llm_extra_headers={"X-Llm": f"Bearer {sealed_marker('llm-resolved')}"},
        )
    )

    config = calls[0]["config"]
    embedding_call_args = config.embedding_models["default_embedding_model"].call_args
    completion_call_args = config.completion_models["default_completion_model"].call_args
    assert embedding_call_args["extra_headers"] == {"X-Emb": "emb-resolved"}
    assert completion_call_args["extra_headers"] == {"X-Llm": "Bearer llm-resolved"}


async def test_request_connection_and_settings_reach_both_graphrag_models(
    orchestrator, index_tables, searcher
):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await orchestrator.execute(
        _request(
            GraphBasicSearchConfig(),
            embedding_connection={"api_base": "http://emb-gateway/v1"},
            llm_connection={"api_base": "http://llm-gateway/v1", "aws_region_name": "eu-west-1"},
            embedding_parameters={"dimensions": 256},
            llm_parameters={"temperature": 0.1},
        )
    )

    config = calls[0]["config"]
    embedding_model = config.embedding_models["default_embedding_model"]
    completion_model = config.completion_models["default_completion_model"]
    assert embedding_model.api_base == "http://emb-gateway/v1"
    assert completion_model.api_base == "http://llm-gateway/v1"
    assert completion_model.call_args["aws_region_name"] == "eu-west-1"
    assert embedding_model.call_args["dimensions"] == 256
    assert completion_model.call_args["temperature"] == 0.1


@pytest.mark.parametrize(
    ("provider", "model", "embedding_parameters", "expected"),
    [
        ("cohere", "embed-english-v3.0", {}, {"input_type": "search_query"}),
        (
            "gemini",
            "gemini-embedding-001",
            {"task_type": "retrieval_document"},
            {"task_type": "RETRIEVAL_QUERY"},
        ),
        ("gemini", "gemini-embedding-001", {}, {"task_type": "RETRIEVAL_QUERY"}),
        (
            "google_ai",
            "gemini/gemini-embedding-001",
            {"task_type": "retrieval_document"},
            {"task_type": "RETRIEVAL_QUERY"},
        ),
        # Google's docs: task_type cannot be used with gemini-embedding-2.
        ("gemini", "gemini/gemini-embedding-2", {}, {}),
        (
            "gemini",
            "gemini/gemini-embedding-2-preview",
            {"task_type": "semantic_similarity"},
            {"task_type": "SEMANTIC_SIMILARITY"},
        ),
    ],
    ids=[
        "cohere",
        "gemini",
        "gemini-without-a-task-type",
        "gemini-alias",
        "gemini-2-without-a-task-type",
        "gemini-2-keeps-its-task-type",
    ],
)
async def test_the_query_is_embedded_as_a_query(
    output_directory,
    index_tables,
    searcher,
    graphrag_embedding_api,
    provider,
    model,
    embedding_parameters,
    expected,
):
    embedding_model = ModelConfig(model_provider=provider, model=model, api_key="set-by-request")
    repo = FakeGraphRagRepo(output_directory, embedding_model=embedding_model)
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await GraphSearchOrchestrator(FakeUoW(repo), CRYPTOGRAPHER).execute(
        _request(GraphBasicSearchConfig(), embedding_parameters=embedding_parameters)
    )

    # graphrag's searchers embed the query this way, through the config they are given.
    searched_with = calls[0]["config"].embedding_models["default_embedding_model"]
    await create_embedding(searched_with).embedding_async(input=["what is the meaning?"])
    request = graphrag_embedding_api.await_args.kwargs
    sent = {k: v for k, v in request.items() if k in ("input_type", "task_type")}
    assert sent == expected


async def test_the_main_secret_arguments_name_the_keys_both_graphrag_models_send(
    orchestrator, index_tables, searcher
):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await orchestrator.execute(
        _request(
            GraphBasicSearchConfig(),
            embedding_main_secret_argument="oci_key",
            llm_main_secret_argument="oci_key",
        )
    )

    config = calls[0]["config"]
    embedding_model = config.embedding_models["default_embedding_model"]
    completion_model = config.completion_models["default_completion_model"]
    assert (embedding_model.api_key, embedding_model.call_args["oci_key"]) == (None, "sk-emb")
    assert (completion_model.api_key, completion_model.call_args["oci_key"]) == (None, "sk-llm")


async def test_no_extra_headers_leaves_call_args_without_headers(
    orchestrator, index_tables, searcher
):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    await orchestrator.execute(_request(GraphBasicSearchConfig()))

    config = calls[0]["config"]
    assert "extra_headers" not in config.embedding_models["default_embedding_model"].call_args
    assert "extra_headers" not in config.completion_models["default_completion_model"].call_args


@pytest.mark.parametrize(
    ("field", "overrides"),
    [
        ("embedding API key", {"embedding_api_key": "sk-never-sealed"}),
        ("LLM API key", {"llm_api_key": "sk-never-sealed"}),
        (
            "LLM request headers",
            {"llm_extra_headers": {"X-Key": "epicstaff_secret(sk-never-sealed)"}},
        ),
    ],
    ids=["embedding-api-key", "llm-api-key", "llm-header-marker"],
)
async def test_secret_that_cannot_be_decrypted_fails_the_search_without_its_value(
    orchestrator, index_tables, searcher, field, overrides
):
    calls = searcher(GraphSearchMethodEnum.BASIC)

    with pytest.raises(SecretDecryptError) as raised:
        await orchestrator.execute(_request(GraphBasicSearchConfig(), **overrides))

    assert calls == []
    assert field in str(raised.value)
    assert "sk-never-sealed" not in str(raised.value)


def _pricing(**overrides) -> GraphPricingConfig:
    values = {
        "embedding": EmbeddingConfig(provider="openai", model="text-embedding-3-small"),
        "llm_provider": "openai",
        "llm_model": "no-such-model-x",
    }
    return GraphPricingConfig(**{**values, **overrides})


def _install_metered_searcher(monkeypatch, *, embedding=0, input_tokens=0, output_tokens=0):
    """A searcher that reports usage the way graphrag's metrics store does."""

    async def metered_searcher(**kwargs):
        tally = usage_metrics._current_tally.get()
        tally.embedding_tokens += embedding
        tally.llm_input_tokens += input_tokens
        tally.llm_output_tokens += output_tokens
        return "answer", None

    method = GraphSearchMethodEnum.LOCAL
    real_spec = GraphSearchOrchestrator._SEARCH_MAP[method]
    monkeypatch.setitem(
        GraphSearchOrchestrator._SEARCH_MAP,
        method,
        SearchSpecification(
            searcher=metered_searcher,
            config_field=real_spec.config_field,
            config_model=real_spec.config_model,
            required_files=real_spec.required_files,
            optional_files=real_spec.optional_files,
            extra_kwargs=real_spec.extra_kwargs,
        ),
    )


async def test_search_reports_metered_embedding_and_llm_usage_with_custom_llm_prices(
    monkeypatch, output_directory, index_tables
):
    _install_metered_searcher(monkeypatch, embedding=10, input_tokens=100, output_tokens=20)
    pricing = _pricing(input_cost_per_token=0.001, output_cost_per_token=0.002)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(output_directory, pricing)), CRYPTOGRAPHER)

    result = await orchestrator.execute(_request(GraphLocalSearchConfig()))

    usage = result.usage
    assert (usage.embedding_tokens, usage.llm_input_tokens, usage.llm_output_tokens) == (
        10,
        100,
        20,
    )
    assert usage.llm_cost_usd == pytest.approx(100 * 0.001 + 20 * 0.002)
    assert usage.embedding_cost_usd is not None


async def test_search_counts_the_grounding_judge_call_in_the_usage(
    monkeypatch, output_directory, index_tables
):
    _install_metered_searcher(monkeypatch, input_tokens=100, output_tokens=20)

    async def metered_guard(query, response, context, config, method, rag_id):
        tally = usage_metrics._current_tally.get()
        tally.llm_input_tokens += 7
        tally.llm_output_tokens += 1
        return response

    monkeypatch.setattr(graph_search, "apply_grounding_guard", metered_guard)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(output_directory, _pricing())), CRYPTOGRAPHER)

    result = await orchestrator.execute(_request(GraphLocalSearchConfig()))

    assert (result.usage.llm_input_tokens, result.usage.llm_output_tokens) == (107, 21)


async def test_search_cost_is_unknown_for_an_unpriced_llm(
    monkeypatch, output_directory, index_tables
):
    _install_metered_searcher(monkeypatch, input_tokens=5, output_tokens=5)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(output_directory, _pricing())), CRYPTOGRAPHER)

    result = await orchestrator.execute(_request(GraphLocalSearchConfig()))

    assert result.usage.llm_cost_usd is None
    assert result.usage.to_token_usage()["total_tokens"] == 10


async def test_search_still_returns_tokens_when_pricing_cannot_be_resolved(
    monkeypatch, output_directory, index_tables
):
    _install_metered_searcher(monkeypatch, embedding=3, input_tokens=5, output_tokens=2)
    orchestrator = GraphSearchOrchestrator(FakeUoW(FakeGraphRagRepo(output_directory, None)), CRYPTOGRAPHER)

    result = await orchestrator.execute(_request(GraphLocalSearchConfig()))

    assert result.usage == SearchUsage(embedding_tokens=3, llm_input_tokens=5, llm_output_tokens=2)
