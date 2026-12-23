"""Provider credentials of the crewai tools come from the tool configuration.

Each credential is declared `"input_type": "user_input"` in args_schema.json, so
the agent never sees it, and main() reads it from the module globals the
sandbox seeds from the configuration. A value the agent passes as a stray
kwarg is ignored, a missing one is reported as an error string, and a provider
error never echoes the secret back to the agent. What the qdrant and scrapfly tools
return, what the vision tool asks and what the mongodb tool embeds are covered here
too, on the same fakes.

The providers' SDKs are replaced by fakes that record the credentials they are
built with. Several SDKs are not installed in the test environment (built-in tools
run in the sandbox's builtin_tools venv), so the fakes are installed into sys.modules
before the tool is loaded.
"""

import json
import sys
from dataclasses import dataclass
from types import ModuleType, SimpleNamespace
from typing import Callable

import pytest

from conftest import TOOLS_ROOT, load_tool_main

SRC_DIR = TOOLS_ROOT.parent.parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from shared.models.variable_conversion import args_schema_to_variables  # noqa: E402

SECRET = "secret-from-config"
AGENT_VALUE = "value-the-agent-made-up"
MISSING_SETTING = "is required but not configured"


class ProviderCalls:
    """What the fake SDKs were given; `fail` makes their operation raise an
    error whose message carries every credential, like a careless SDK might."""

    def __init__(self):
        self.credentials: list[tuple] = []
        self.chat_messages: list[dict] = []
        self.embedding_requests: list[dict] = []
        self.scrape_result: dict = {"content": "page content"}
        self.qdrant_points = [SimpleNamespace(payload={"text": "found"}, score=0.9)]
        self.fail = False

    def record(self, *credentials):
        self.credentials.append(credentials)

    def operation(self, result):
        if self.fail:
            raise ConnectionError(f"provider failed, credentials={self.credentials}")
        return result


def _module(monkeypatch, name, **attributes):
    module = ModuleType(name)
    module.__dict__.update(attributes)
    monkeypatch.setitem(sys.modules, name, module)
    return module


def _fake_openai(monkeypatch, calls: ProviderCalls):
    import openai

    def client(api_key):
        calls.record("openai", api_key)
        content = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="described"))])
        embedding = SimpleNamespace(data=[SimpleNamespace(embedding=[0.1, 0.2])])

        def create_chat_completion(messages, **kwargs):
            calls.chat_messages.extend(messages)
            return calls.operation(content)

        def create_embedding(**kwargs):
            calls.embedding_requests.append(kwargs)
            return calls.operation(embedding)

        return SimpleNamespace(
            chat=SimpleNamespace(completions=SimpleNamespace(create=create_chat_completion)),
            embeddings=SimpleNamespace(create=create_embedding),
        )

    monkeypatch.setattr(openai, "OpenAI", client)
    monkeypatch.setattr(openai, "Client", client)


def _fake_scrapfly(monkeypatch, calls: ProviderCalls):
    class ScrapflyClient:
        def __init__(self, key):
            calls.record("scrapfly", key)

        def scrape(self, config):
            return calls.operation(SimpleNamespace(scrape_result=calls.scrape_result))

    _module(monkeypatch, "scrapfly", ScrapflyClient=ScrapflyClient, ScrapeConfig=lambda url, **kwargs: url)


def _fake_qdrant(monkeypatch, calls: ProviderCalls):
    _fake_openai(monkeypatch, calls)

    class QdrantClient:
        def __init__(self, url, api_key):
            calls.record("qdrant", url, api_key)

        def query_points(self, **kwargs):
            # The real client answers with a QueryResponse, whose hits are in `.points`.
            return calls.operation(SimpleNamespace(points=calls.qdrant_points))

    _module(monkeypatch, "qdrant_client", QdrantClient=QdrantClient)
    _module(monkeypatch, "qdrant_client.http")
    _module(
        monkeypatch,
        "qdrant_client.http.models",
        Filter=SimpleNamespace,
        FieldCondition=SimpleNamespace,
        MatchValue=SimpleNamespace,
    )


def _fake_mongodb(monkeypatch, calls: ProviderCalls):
    _fake_openai(monkeypatch, calls)

    class MongoClient:
        def __init__(self, connection_string, driver):
            calls.record("mongodb", connection_string)

        def __getitem__(self, database_name):
            collection = SimpleNamespace(aggregate=lambda pipeline: calls.operation([{"text": "found"}]))
            return {"docs": collection}

    _module(monkeypatch, "pymongo", MongoClient=MongoClient)
    _module(monkeypatch, "pymongo.driver_info", DriverInfo=lambda **kwargs: None)
    _module(monkeypatch, "bson")
    _module(monkeypatch, "bson.json_util", dumps=json.dumps)
    sys.modules["bson"].json_util = sys.modules["bson.json_util"]


@dataclass
class CredentialCase:
    tool_dir: str
    config: dict
    fake_provider: Callable
    call: Callable
    # Exactly what the providers must receive when `config` is set.
    expected_credentials: list[tuple]


CASES = [
    CredentialCase(
        "crewai_scrapfly_scrape_website_tool",
        {"api_key": SECRET},
        _fake_scrapfly,
        lambda tool: tool.main(url="https://example.com", api_key=AGENT_VALUE),
        [("scrapfly", SECRET)],
    ),
    CredentialCase(
        "crewai_vision_tool",
        {"openai_api_key": SECRET},
        _fake_openai,
        lambda tool: tool.main(image_path_url="https://example.com/a.png", openai_api_key=AGENT_VALUE),
        [("openai", SECRET)],
    ),
    CredentialCase(
        "crewai_qdrant_search_tool",
        {"qdrant_url": "https://qdrant.internal", "qdrant_api_key": SECRET, "openai_api_key": SECRET},
        _fake_qdrant,
        lambda tool: tool.main(
            query="vectors", collection_name="docs", qdrant_url=AGENT_VALUE, openai_api_key=AGENT_VALUE
        ),
        [("qdrant", "https://qdrant.internal", SECRET), ("openai", SECRET)],
    ),
    CredentialCase(
        "crewai_mongodb_vector_search_tool",
        {"connection_string": "mongodb://db.internal", "openai_api_key": SECRET},
        _fake_mongodb,
        lambda tool: tool.main(
            query="vectors", database_name="db", collection_name="docs", connection_string=AGENT_VALUE
        ),
        [("openai", SECRET), ("mongodb", "mongodb://db.internal")],
    ),
]
EACH_CASE = pytest.mark.parametrize("case", CASES, ids=[case.tool_dir for case in CASES])


def _load(case: CredentialCase, monkeypatch, config: dict) -> tuple[ModuleType, ProviderCalls]:
    calls = ProviderCalls()
    case.fake_provider(monkeypatch, calls)
    tool = load_tool_main(case.tool_dir)
    for name, value in config.items():
        setattr(tool, name, value)
    return tool, calls


@EACH_CASE
def test_credentials_are_configuration_fields_the_agent_never_sees(case):
    schema = json.loads((TOOLS_ROOT / case.tool_dir / "args_schema.json").read_text())

    input_types = {variable["name"]: variable["input_type"] for variable in args_schema_to_variables(schema)}

    assert {name: input_types.get(name) for name in case.config} == dict.fromkeys(case.config, "user_input")


@EACH_CASE
def test_configured_credentials_reach_the_provider_and_agent_values_are_ignored(case, monkeypatch):
    tool, calls = _load(case, monkeypatch, case.config)

    case.call(tool)

    assert calls.credentials == case.expected_credentials


@EACH_CASE
def test_missing_credentials_are_reported_without_calling_the_provider(case, monkeypatch):
    tool, calls = _load(case, monkeypatch, {})

    result = case.call(tool)

    assert MISSING_SETTING in str(result)
    assert calls.credentials == []


@EACH_CASE
def test_provider_errors_do_not_echo_the_credentials(case, monkeypatch):
    tool, calls = _load(case, monkeypatch, case.config)
    calls.fail = True

    result = case.call(tool)

    assert result is not None
    assert SECRET not in str(result)


CASE_BY_TOOL = {case.tool_dir: case for case in CASES}


@pytest.mark.parametrize(
    ("points", "expected"),
    [
        (
            [
                SimpleNamespace(payload={"text": "first", "metadata": {"page": 1}}, score=0.9),
                SimpleNamespace(payload={"text": "second", "metadata": {"page": 2}}, score=0.7),
                SimpleNamespace(payload=None, score=0.5),
            ],
            [
                {"metadata": {"page": 1}, "context": "first", "score": 0.9},
                {"metadata": {"page": 2}, "context": "second", "score": 0.7},
                {"metadata": {}, "context": "", "score": 0.5},
            ],
        ),
        ([], []),
    ],
    ids=["several-hits", "no-hits"],
)
def test_qdrant_search_returns_every_hit_in_order(points, expected, monkeypatch):
    case = CASE_BY_TOOL["crewai_qdrant_search_tool"]
    tool, calls = _load(case, monkeypatch, case.config)
    calls.qdrant_points = points

    result = tool.main(query="vectors", collection_name="docs")

    assert json.loads(result) == expected


@pytest.mark.parametrize(
    ("arguments", "expected_text"),
    [
        ({"question": "How many cats are there?"}, "How many cats are there?"),
        ({}, "What's in this image?"),
    ],
    ids=["own-question", "default-question"],
)
def test_vision_tool_asks_the_agents_question_about_the_image(arguments, expected_text, monkeypatch):
    case = CASE_BY_TOOL["crewai_vision_tool"]
    tool, calls = _load(case, monkeypatch, case.config)

    tool.main(image_path_url="https://example.com/a.png", **arguments)

    [message] = calls.chat_messages
    assert [part["text"] for part in message["content"] if part["type"] == "text"] == [expected_text]


def test_vision_question_is_an_optional_argument_the_agent_can_set():
    schema = json.loads((TOOLS_ROOT / "crewai_vision_tool" / "args_schema.json").read_text())

    [question] = [variable for variable in args_schema_to_variables(schema) if variable["name"] == "question"]

    assert (question["input_type"], question["required"]) == ("agent_input", False)


@pytest.mark.parametrize(
    ("embedding_model", "expected_size"),
    [
        ("text-embedding-3-large", {"dimensions": 256}),
        ("text-embedding-3-small", {"dimensions": 256}),
        ("text-embedding-ada-002", {}),
    ],
)
def test_mongodb_sends_the_vector_size_only_to_models_that_take_one(embedding_model, expected_size, monkeypatch):
    case = CASE_BY_TOOL["crewai_mongodb_vector_search_tool"]
    tool, calls = _load(case, monkeypatch, case.config)

    result = tool.main(
        query="vectors", database_name="db", collection_name="docs", embedding_model=embedding_model, dimensions=256
    )

    assert "found" in result
    assert calls.embedding_requests == [{"input": ["vectors"], "model": embedding_model, **expected_size}]


@pytest.mark.parametrize("scrape_result", [{"content": ""}, {"content": None}, {}], ids=["blank", "null", "absent"])
def test_scrapfly_says_so_when_the_page_has_no_content(scrape_result, monkeypatch):
    case = CASE_BY_TOOL["crewai_scrapfly_scrape_website_tool"]
    tool, calls = _load(case, monkeypatch, case.config)
    calls.scrape_result = scrape_result

    assert "https://example.com" in tool.main(url="https://example.com")


def test_scrapfly_failure_is_reported_even_if_the_removed_ignore_flag_is_still_sent(monkeypatch):
    case = CASE_BY_TOOL["crewai_scrapfly_scrape_website_tool"]
    tool, calls = _load(case, monkeypatch, case.config)
    calls.fail = True

    result = tool.main(url="https://example.com", ignore_scrape_failures=True)

    assert result.startswith("Error scraping https://example.com")


@pytest.mark.parametrize(
    ("tool_dir", "removed_argument"),
    [
        ("crewai_mongodb_vector_search_tool", "text_key"),
        ("crewai_scrapfly_scrape_website_tool", "ignore_scrape_failures"),
    ],
)
def test_removed_argument_is_not_offered_to_the_agent(tool_dir, removed_argument):
    schema = json.loads((TOOLS_ROOT / tool_dir / "args_schema.json").read_text())

    assert removed_argument not in {variable["name"] for variable in args_schema_to_variables(schema)}
