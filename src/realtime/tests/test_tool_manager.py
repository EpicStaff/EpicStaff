import pytest
from unittest.mock import AsyncMock, MagicMock

from tests.fixtures import DummyToolExecutor
from tests.conftest import CONNECTION_KEY, seal


@pytest.mark.parametrize(
    ("with_controller", "rag_type_id", "expected_tools"),
    [
        (True, "naive:2", {"stop_agent_tool", "knowledge_tool"}),
        # A collection is only searchable once its RAG type is known.
        (True, None, {"stop_agent_tool"}),
        # ElevenLabs has its own VAD, so no mode controller and no stop tool.
        (False, "naive:2", {"knowledge_tool"}),
    ],
    ids=["both", "collection-without-rag-type", "no-mode-controller"],
)
def test_built_in_tools_are_registered_for_the_session(tool_manager, sample_chat_data, with_controller, rag_type_id, expected_tools):
    from src.shared.models import NaiveRagSearchConfig

    sample_chat_data.rag_type_id = rag_type_id
    sample_chat_data.rag_search_config = NaiveRagSearchConfig()

    tool_manager.register_tools_from_rt_agent_chat_data(
        sample_chat_data, chat_mode_controller=MagicMock() if with_controller else None
    )

    executors = tool_manager.connection_tool_executors[CONNECTION_KEY]
    assert {executor.tool_name for executor in executors} == expected_tools


@pytest.mark.asyncio
async def test_execute_matching_tool(tool_manager):
    tool = DummyToolExecutor(name="custom_tool")
    tool_manager.connection_tool_executors[CONNECTION_KEY] = [tool]

    result = await tool_manager.execute(
        CONNECTION_KEY, "custom_tool", {"query": "test input"}
    )

    assert result["status"] == "ok"
    assert result["tool"] == "custom_tool"
    assert result["args"]["query"] == "test input"


@pytest.mark.asyncio
async def test_execute_unknown_tool(tool_manager):
    tool = DummyToolExecutor(name="known_tool")
    tool_manager.connection_tool_executors[CONNECTION_KEY] = [tool]

    result = await tool_manager.execute(CONNECTION_KEY, "missing_tool", {})

    assert result == "missing_tool not found"


@pytest.mark.asyncio
async def test_get_realtime_tool_models(tool_manager):
    tool1 = DummyToolExecutor(name="t1")
    tool2 = DummyToolExecutor(name="t2")
    tool_manager.connection_tool_executors[CONNECTION_KEY] = [tool1, tool2]

    models = await tool_manager.get_realtime_tool_models(CONNECTION_KEY)

    assert len(models) == 2
    assert models[0]["name"] == "t1"
    assert models[1]["name"] == "t2"


def test_only_tools_with_an_access_key_get_the_chats_storage_account(tool_manager, sample_chat_data):
    """The chat's account reaches each python tool minted for it (one with a
    `storage_access_key`), and no other tool."""
    from src.shared.models import (
        BaseToolData,
        PythonCodeData,
        PythonCodeToolData,
        StorageCredentials,
    )
    from tool_executors import PythonCodeToolExecutor

    def python_tool(tool_id: int, storage_access_key: str | None) -> BaseToolData:
        return BaseToolData(
            unique_name=f"python-code-tool:{tool_id}",
            data=PythonCodeToolData(
                id=tool_id,
                name=f"Tool {tool_id}",
                description="",
                python_code=PythonCodeData(
                    code="def main(**kw): return kw",
                    entrypoint="main",
                    use_storage=storage_access_key is not None,
                    storage_allowed_paths=["reports/"] if storage_access_key else None,
                    storage_access_key=storage_access_key,
                ),
            ),
        )

    storage_credentials = StorageCredentials(access_key="test-access", secret_key="test-secret")
    sample_chat_data.storage_credentials = storage_credentials
    sample_chat_data.tools = [python_tool(1, "access-chat"), python_tool(2, None)]

    tool_manager.connection_tool_executors = {}
    tool_manager.register_tools_from_rt_agent_chat_data(
        sample_chat_data, chat_mode_controller=MagicMock()
    )

    executors = tool_manager.connection_tool_executors[CONNECTION_KEY]
    assert {
        executor.tool_name: executor.storage_credentials
        for executor in executors
        if isinstance(executor, PythonCodeToolExecutor)
    } == {"Tool_1": storage_credentials, "Tool_2": None}


@pytest.mark.asyncio
async def test_rag_secrets_reach_knowledge_still_sealed(tool_manager, sample_chat_data):
    """knowledge_new decrypts the RAG secrets itself; realtime must not open them."""
    from src.shared.models import NaiveRagSearchConfig

    sealed_embedder_api_key = seal("sk-embedder")
    sealed_llm_api_key = seal("sk-llm")
    embedder_headers = {"Authorization": f"Bearer epicstaff_secret({seal('sk-embedder-header')})"}
    llm_headers = {"X-Llm-Key": f"epicstaff_secret({seal('sk-llm-header')})"}
    sample_chat_data.rag_type_id = "naive:2"
    sample_chat_data.rag_search_config = NaiveRagSearchConfig()
    sample_chat_data.rag_embedder_api_key = sealed_embedder_api_key
    sample_chat_data.rag_llm_api_key = sealed_llm_api_key
    sample_chat_data.rag_embedder_extra_headers = embedder_headers
    sample_chat_data.rag_llm_extra_headers = llm_headers
    tool_manager.knowledge_client.search = AsyncMock(return_value=[])
    tool_manager.register_tools_from_rt_agent_chat_data(sample_chat_data)

    await tool_manager.execute(CONNECTION_KEY, "knowledge_tool", {"query": "q"})

    target = tool_manager.knowledge_client.search.call_args.args[0]
    assert target.embedder_api_key == sealed_embedder_api_key
    assert target.llm_api_key == sealed_llm_api_key
    assert target.embedder_extra_headers == embedder_headers
    assert target.llm_extra_headers == llm_headers
