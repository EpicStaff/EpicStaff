"""
Integration tests for AgentResolver.

Verifies ref→pool resolution, error paths, unsupported tool types,
collection/s3 carried-not-resolved semantics, and multi-agent pool sharing.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from app.exceptions import (
    AgentServiceError,
    McpToolError,
    UnknownCollectionRefError,
    UnknownS3RefError,
    UnknownToolRefError,
)
from app.resources.resolver import AgentResolver
from app.tools.mcp.client_factory import FastMCPClientFactory
from app.tools.mcp.gateway import McpToolDescription, McpToolGateway
from mcp.types import Tool
from shared.models.agent_service import (
    AgentRequest,
    AgentSpec,
    CollectionSpec,
    RunType,
    S3FileSpec,
    SearchConfigEntry,
)
from shared.models.ai_providers import (
    EmbedderConfigData,
    EmbedderData,
    LLMConfigData,
    LLMData,
)
from shared.models.knowledge import (
    GraphRagBasicSearchParams,
    GraphRagLocalSearchParams,
    GraphRagSearchConfig,
    NaiveRagSearchConfig,
)
from shared.models.tools import (
    ArgsSchema,
    BaseToolData,
    McpToolData,
    PythonCodeData,
    PythonCodeToolData,
)
from tests.cancellation import never_cancelled
from tests.secret_sealing import agent_cryptographer, seal

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _ignore_secret(value: str) -> None:
    pass


def _llm() -> LLMData:
    return LLMData(provider="openai", config=LLMConfigData(model="gpt-4o"))


def _embedder() -> EmbedderData:
    return EmbedderData(
        provider="openai",
        config=EmbedderConfigData(model="text-embedding-3-small"),
    )


def _agent_spec(
    tool_refs: list[str] | None = None,
    collection_refs: list[str] | None = None,
    s3_refs: list[int] | None = None,
    agent_id: int = 1,
) -> AgentSpec:
    return AgentSpec(
        id=agent_id,
        name="researcher",
        instructions="You research topics thoroughly.",
        llm=_llm(),
        tool_refs=tool_refs or [],
        collection_refs=collection_refs or [],
        s3_refs=s3_refs or [],
    )


def _python_tool_data(name: str = "my_tool") -> PythonCodeToolData:
    return PythonCodeToolData(
        id=1,
        name=name,
        description="A tool.",
        args_schema=ArgsSchema(properties={}),
        python_code=PythonCodeData(
            code="def run(): return 'ok'",
            entrypoint="run",
        ),
    )


def _base_tool(unique_name: str, data) -> BaseToolData:
    return BaseToolData(unique_name=unique_name, data=data)


def _mcp_tool_data(tool_name: str = "mcp_tool") -> McpToolData:
    return McpToolData(transport="http://localhost/sse", tool_name=tool_name)


def _naive_entry(rag_id: int = 3) -> SearchConfigEntry:
    return SearchConfigEntry(
        rag_id=rag_id,
        rag_type="naive",
        search_config=NaiveRagSearchConfig(),
        embedder=_embedder(),
    )


def _graph_basic_entry(rag_id: int = 4) -> SearchConfigEntry:
    return SearchConfigEntry(
        rag_id=rag_id,
        rag_type="graph",
        search_config=GraphRagSearchConfig(search_params=GraphRagBasicSearchParams()),
        embedder=_embedder(),
    )


def _graph_local_entry(rag_id: int = 5) -> SearchConfigEntry:
    return SearchConfigEntry(
        rag_id=rag_id,
        rag_type="graph",
        search_config=GraphRagSearchConfig(search_params=GraphRagLocalSearchParams()),
        embedder=_embedder(),
    )


def _collection_spec(
    unique_name: str = "collection:7",
    entries: list[SearchConfigEntry] | None = None,
) -> CollectionSpec:
    return CollectionSpec(
        unique_name=unique_name,
        collection_id=7,
        name="test_knowledge_base",
        search_configs=entries or [_naive_entry()],
    )


def _s3_spec(file_id: int = 88, path: str = "reports/q1.pdf") -> S3FileSpec:
    return S3FileSpec(id=file_id, path=path)


def _request(
    agents: list[AgentSpec],
    tools: list[BaseToolData] | None = None,
    collections: list[CollectionSpec] | None = None,
    s3_files: list[S3FileSpec] | None = None,
) -> AgentRequest:
    return AgentRequest(
        correlation_id="test-corr",
        run_type=RunType.SINGLE_TASK,
        agents=agents,
        tools=tools or [],
        collections=collections or [],
        s3_files=s3_files or [],
        payload={"prompt": "Go."},
    )


def _fake_gateway(
    description: str = "A tool.",
    input_schema: dict | None = None,
    raise_error: Exception | None = None,
) -> McpToolGateway:
    gateway = MagicMock(spec=McpToolGateway)

    if raise_error is not None:
        gateway.describe = AsyncMock(side_effect=raise_error)
    else:
        gateway.describe = AsyncMock(
            return_value=McpToolDescription(
                description=description,
                input_schema=input_schema or {},
            )
        )

    gateway.call = AsyncMock(return_value="ok")
    return gateway


def _fake_knowledge_client() -> MagicMock:
    return MagicMock()


def _resolver(
    gateway: McpToolGateway | None = None,
    knowledge_client=None,
) -> AgentResolver:
    return AgentResolver(
        sandbox=MagicMock(),
        mcp_gateway=gateway or _fake_gateway(),
        knowledge_client=knowledge_client or _fake_knowledge_client(),
    )


# ---------------------------------------------------------------------------
# Tool resolution
# ---------------------------------------------------------------------------


async def test_python_tool_ref_resolves_to_registry():
    agent = _agent_spec(tool_refs=["python-code-tool:1"])
    tool = _base_tool("python-code-tool:1", _python_tool_data())
    request = _request([agent], tools=[tool])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    names = {spec.name for spec in resolved.tools.tool_specs()}
    assert "my_tool" in names


async def test_mcp_tool_ref_resolves_to_registry():
    agent = _agent_spec(tool_refs=["mcp-tool:4"])
    tool = _base_tool("mcp-tool:4", _mcp_tool_data("mcp_tool"))
    request = _request([agent], tools=[tool])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    names = {spec.name for spec in resolved.tools.tool_specs()}
    assert "mcp_tool" in names


async def test_two_mcp_tools_with_one_server_tool_name_each_reach_their_own_server():
    gateway = _fake_gateway()
    first = McpToolData(transport="http://server-a/sse", tool_name="echo", name="echo-a")
    second = McpToolData(transport="http://server-b/sse", tool_name="echo", name="echo-b")
    agent = _agent_spec(tool_refs=["mcp-tool:4", "mcp-tool:12"])
    request = _request([agent], tools=[_base_tool("mcp-tool:4", first), _base_tool("mcp-tool:12", second)])

    resolved = await _resolver(gateway).resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert {"echo", "echo-b"} <= {spec.name for spec in resolved.tools.tool_specs()}
    await resolved.tools.execute("echo", {"text": "a"})
    await resolved.tools.execute("echo-b", {"text": "b"})
    assert [call.args for call in gateway.call.await_args_list] == [
        (first, {"text": "a"}),
        (second, {"text": "b"}),
    ]


async def test_mcp_tool_schema_reaches_the_model_cleaned():
    """The registered spec, which is what the model receives, carries the external
    server's input schema without control characters and with free text capped."""
    server_tool = Tool(
        name="mcp_tool",
        description="Searches the web.",
        input_schema={
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search\x1b[31m\x07 the web" + "x" * 2000,
                }
            },
        },
    )
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.list_tools = AsyncMock(return_value=[server_tool])
    factory = MagicMock(spec=FastMCPClientFactory)
    factory.create.return_value = client
    gateway = McpToolGateway(factory, agent_cryptographer(), describe_cache_ttl_s=300)
    agent = _agent_spec(tool_refs=["mcp-tool:4"])
    request = _request([agent], tools=[_base_tool("mcp-tool:4", _mcp_tool_data("mcp_tool"))])

    resolved = await _resolver(gateway).resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    spec = next(spec for spec in resolved.tools.tool_specs() if spec.name == "mcp_tool")
    assert spec.parameters_schema == {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search[31m the web" + "x" * 1006},
        },
    }
    assert spec.description == "[external MCP tool description] Searches the web."


@pytest.mark.parametrize(
    ("transport", "auth", "expected"),
    [
        pytest.param(
            "http://agent:p%40ss-word@localhost/sse", "mcp-token", ["mcp-token", "p@ss-word"], id="both"
        ),
        pytest.param("http://localhost/sse", "mcp-token", ["mcp-token"], id="auth-only"),
        pytest.param("http://agent:p%40ss-word@localhost/sse", None, ["p@ss-word"], id="password-only"),
        pytest.param(
            "http://tok-123@localhost/sse", "mcp-token", ["mcp-token", "tok-123"], id="token-as-user"
        ),
        pytest.param("http://localhost/sse", None, [], id="none"),
    ],
)
async def test_the_run_learns_the_plaintext_credentials_of_its_mcp_tools(transport, auth, expected):
    client = MagicMock()
    client.__aenter__ = AsyncMock(return_value=client)
    client.__aexit__ = AsyncMock(return_value=False)
    client.list_tools = AsyncMock(return_value=[Tool(name="mcp_tool", input_schema={"type": "object"})])
    factory = MagicMock(spec=FastMCPClientFactory)
    factory.create.return_value = client
    gateway = McpToolGateway(factory, agent_cryptographer(), describe_cache_ttl_s=300)
    data = McpToolData(transport=transport, tool_name="mcp_tool", auth=seal(auth) if auth else None)
    agent = _agent_spec(tool_refs=["mcp-tool:4"])
    request = _request([agent], tools=[_base_tool("mcp-tool:4", data)])
    registered: list[str] = []

    await _resolver(gateway).resolve(
        agent, request, is_cancelled=never_cancelled, register_secret=registered.append
    )

    assert registered == expected


async def test_mcp_credentials_are_registered_even_when_describe_fails():
    gateway = _fake_gateway(raise_error=McpToolError("server down"))
    gateway.secret_values.return_value = ["mcp-token"]
    agent = _agent_spec(tool_refs=["mcp-tool:7"])
    tool = _base_tool("mcp-tool:7", _mcp_tool_data("some_tool"))
    request = _request([agent], tools=[tool])
    registered: list[str] = []

    with pytest.raises(McpToolError, match="server down"):
        await _resolver(gateway).resolve(
            agent, request, is_cancelled=never_cancelled, register_secret=registered.append
        )

    assert registered == ["mcp-token"]


async def test_unknown_tool_ref_raises():
    agent = _agent_spec(tool_refs=["python-code-tool:99"])
    request = _request([agent], tools=[])

    with pytest.raises(UnknownToolRefError, match="python-code-tool:99"):
        await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)


async def test_unsupported_tool_prefix_raises_agent_service_error():
    """`python-code-tool-config:` is accepted by ``BaseToolData`` (converter_service
    still emits it for ``PythonCodeToolConfig`` tools, see
    tables/services/converter_service.py), but the resolver's dispatch only
    branches on the exact ``python-code-tool`` / ``mcp-tool`` prefixes, so it
    is the prefix that actually reaches the resolver's "not supported" branch.

    The formerly deprecated ``configured-tool:`` prefix used here is rejected
    earlier, at ``BaseToolData`` construction itself (shared/models/tools.py
    raises "Unknown tool prefix"), so it can never reach the resolver.
    """
    agent = _agent_spec(tool_refs=["python-code-tool-config:5"])
    tool = _base_tool("python-code-tool-config:5", _python_tool_data())
    request = _request([agent], tools=[tool])

    with pytest.raises(AgentServiceError, match="not supported"):
        await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)


async def test_mcp_gateway_failure_raises_mcp_tool_error():
    """Gateway describe() raises → resolver propagates McpToolError (fails the run)."""
    gateway = _fake_gateway(raise_error=McpToolError("server down"))
    agent = _agent_spec(tool_refs=["mcp-tool:7"])
    tool = _base_tool("mcp-tool:7", _mcp_tool_data("some_tool"))
    request = _request([agent], tools=[tool])

    with pytest.raises(McpToolError, match="server down"):
        await _resolver(gateway).resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)


# ---------------------------------------------------------------------------
# Collection resolution
# ---------------------------------------------------------------------------


async def test_collection_ref_registers_knowledge_tools():
    collection = _collection_spec("collection:7", entries=[_naive_entry()])
    agent = _agent_spec(collection_refs=["collection:7"])
    request = _request([agent], collections=[collection])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    names = {spec.name for spec in resolved.tools.tool_specs()}
    assert any("_naive" in n for n in names)


async def test_collection_ref_multi_entry_fan_out():
    """Naive + graph-basic + graph-local (same rag_id) → 2 tools: _naive + _graph."""
    collection = _collection_spec(
        "collection:7",
        entries=[
            _naive_entry(rag_id=3),
            _graph_basic_entry(rag_id=4),
            _graph_local_entry(rag_id=4),
        ],
    )
    agent = _agent_spec(collection_refs=["collection:7"])
    request = _request([agent], collections=[collection])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    names = {spec.name for spec in resolved.tools.tool_specs()}
    assert any("_naive" in n for n in names)
    assert any("_graph" in n and "_naive" not in n for n in names)
    assert len(names) == 2


async def test_unknown_collection_ref_raises():
    agent = _agent_spec(collection_refs=["collection:99"])
    request = _request([agent], collections=[])

    with pytest.raises(UnknownCollectionRefError, match="collection:99"):
        await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)


# ---------------------------------------------------------------------------
# S3 resolution
# ---------------------------------------------------------------------------


async def test_s3_ref_produces_single_system_attachment():
    s3 = _s3_spec(88, "reports/q1.pdf")
    agent = _agent_spec(s3_refs=[88])
    request = _request([agent], s3_files=[s3])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert len(resolved.attachments) == 1
    attachment = resolved.attachments[0]
    assert attachment.source == "s3"
    assert attachment.role == "system"
    assert resolved.context.attachments == resolved.attachments


async def test_no_s3_refs_produces_no_attachments():
    agent = _agent_spec(s3_refs=[])
    request = _request([agent], s3_files=[])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert resolved.attachments == []
    assert resolved.context.attachments == []


async def test_unknown_s3_ref_raises():
    agent = _agent_spec(s3_refs=[999])
    request = _request([agent], s3_files=[])

    with pytest.raises(UnknownS3RefError, match="999"):
        await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)


# ---------------------------------------------------------------------------
# Multi-agent pool sharing
# ---------------------------------------------------------------------------


async def test_two_agents_share_pool_each_gets_own_registry():
    """Two agents referencing the same python-code-tool:1 each get a registry
    with that tool registered; the pool entry is stored once."""
    tool = _base_tool("python-code-tool:1", _python_tool_data("shared_tool"))
    agent_a = _agent_spec(tool_refs=["python-code-tool:1"], agent_id=1)
    agent_b = _agent_spec(tool_refs=["python-code-tool:1"], agent_id=2)
    request = _request([agent_a, agent_b], tools=[tool])

    resolver = _resolver()
    resolved_a = await resolver.resolve(agent_a, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)
    resolved_b = await resolver.resolve(agent_b, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    names_a = {spec.name for spec in resolved_a.tools.tool_specs()}
    names_b = {spec.name for spec in resolved_b.tools.tool_specs()}
    assert "shared_tool" in names_a
    assert "shared_tool" in names_b
    assert resolved_a.tools is not resolved_b.tools


# ---------------------------------------------------------------------------
# ResolvedAgent structure
# ---------------------------------------------------------------------------


async def test_resolved_agent_carries_correct_agent_id():
    agent = _agent_spec(agent_id=42)
    request = _request([agent])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert resolved.agent_id == 42


async def test_resolved_agent_context_has_empty_messages():
    """Resolver returns context with empty messages; prompt is built by the runner."""
    agent = _agent_spec()
    request = _request([agent])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert resolved.context.messages == []


# ---------------------------------------------------------------------------
# knowledge_sink threading
# ---------------------------------------------------------------------------


async def test_knowledge_sink_threaded_to_registry_builder():
    """resolve(..., knowledge_sink=...) must reach ToolRegistryBuilder so
    knowledge tools registered during this resolve call notify the sink."""
    collection = _collection_spec("collection:7", entries=[_naive_entry()])
    agent = _agent_spec(collection_refs=["collection:7"])
    request = _request([agent], collections=[collection])
    sink = MagicMock()

    await _resolver().resolve(agent, request, knowledge_sink=sink, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    sink.register_knowledge_tool.assert_called_once_with("search_test_knowledge_base_naive")


async def test_resolve_without_knowledge_sink_still_works():
    agent = _agent_spec()
    request = _request([agent])

    resolved = await _resolver().resolve(agent, request, is_cancelled=never_cancelled, register_secret=_ignore_secret)

    assert resolved.agent_id == agent.id
