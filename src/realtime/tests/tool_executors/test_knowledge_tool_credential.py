"""Realtime forwards the embedder credential Django resolved for it.

Voice-agent knowledge search calls knowledge_new the same way crew does. Django
seals the credential with the transport key and knowledge_new decrypts it, so
realtime passes it along exactly as it was given, still sealed.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from application.tool_manager_service import ToolManagerService
from src.shared.models import RealtimeAgentChatData
from src.shared.models.knowledge import GraphRagBasicSearchParams, GraphRagSearchConfig
from tool_executors.knowledge_tool_executor import KnowledgeSearchToolExecutor
from utils.singleton_meta import SingletonMeta


def _executor(rag_embedder_api_key):
    knowledge_client = AsyncMock()
    knowledge_client.search = AsyncMock(return_value=[])
    executor = KnowledgeSearchToolExecutor(
        knowledge_collection_id=1,
        rag_type_id="naive:2",
        rag_search_config={"search_limit": 3, "similarity_threshold": 0.2},
        knowledge_client=knowledge_client,
        rag_embedder_api_key=rag_embedder_api_key,
    )
    return executor, knowledge_client


async def _searched_target(rag_embedder_api_key):
    """Run one search and return the `KnowledgeSearchTarget` passed to the client."""
    executor, knowledge_client = _executor(rag_embedder_api_key)
    await executor.execute(query="q")
    args, kwargs = knowledge_client.search.call_args
    return args[0]


@pytest.mark.asyncio
async def test_the_credential_reaches_the_search_target():
    target = await _searched_target("sk-rt-agent")

    assert target.embedder_api_key == "sk-rt-agent"


@pytest.mark.asyncio
async def test_no_credential_sends_none():
    target = await _searched_target(None)

    assert target.embedder_api_key is None


@pytest.mark.asyncio
async def test_extra_headers_and_connections_reach_the_search_target():
    knowledge_client = AsyncMock()
    knowledge_client.search = AsyncMock(return_value=[])
    executor = KnowledgeSearchToolExecutor(
        knowledge_collection_id=1,
        rag_type_id="graph:2",
        rag_search_config={"search_params": {"search_method": "basic"}},
        knowledge_client=knowledge_client,
        rag_embedder_extra_headers={"X-Emb": "emb-resolved"},
        rag_llm_extra_headers={"X-Llm": "llm-resolved"},
        rag_embedder_connection={"api_base": "http://emb-gateway/v1"},
        rag_embedder_parameters={"dimensions": 256},
        rag_llm_connection={"aws_region_name": "eu-west-1"},
        rag_llm_parameters={"temperature": 0.1},
        rag_embedder_main_secret_argument="oci_key",
        rag_llm_main_secret_argument="oci_key",
    )

    await executor.execute(query="q")

    target = knowledge_client.search.call_args.args[0]
    assert target.embedder_main_secret_argument == "oci_key"
    assert target.llm_main_secret_argument == "oci_key"
    assert target.embedder_extra_headers == {"X-Emb": "emb-resolved"}
    assert target.llm_extra_headers == {"X-Llm": "llm-resolved"}
    assert target.embedder_connection == {"api_base": "http://emb-gateway/v1"}
    assert target.embedder_parameters == {"dimensions": 256}
    assert target.llm_connection == {"aws_region_name": "eu-west-1"}
    assert target.llm_parameters == {"temperature": 0.1}


@pytest.fixture
def tool_manager_service():
    # A process-wide singleton; drop it so each test registers its own executors.
    SingletonMeta._instances.pop(ToolManagerService, None)
    knowledge_client = AsyncMock()
    knowledge_client.search = AsyncMock(return_value=[])
    yield ToolManagerService(
        python_code_executor_service=MagicMock(), knowledge_client=knowledge_client
    )
    SingletonMeta._instances.pop(ToolManagerService, None)


@pytest.mark.asyncio
async def test_the_chat_data_s_rag_access_reaches_the_search_target(tool_manager_service):
    chat_data = RealtimeAgentChatData(
        role="assistant",
        goal="assist",
        backstory="helpful",
        org_id=1,
        knowledge_collection_id=1,
        rag_type_id="graph:2",
        rag_search_config=GraphRagSearchConfig(search_params=GraphRagBasicSearchParams()),
        rag_embedder_connection={"oci_region": "eu-frankfurt-1"},
        rag_llm_connection={"aws_region_name": "eu-west-1"},
        rag_embedder_main_secret_argument="oci_key",
        rag_llm_main_secret_argument="oci_key",
        rt_model_name="model",
        connection_key="conn-1",
        memory=False,
        wake_word=None,
        temperature=None,
        stop_prompt=None,
        language=None,
        voice_recognition_prompt=None,
        voice="alloy",
    )
    tool_manager_service.register_tools_from_rt_agent_chat_data(chat_data)
    (executor,) = tool_manager_service.connection_tool_executors["conn-1"]

    await executor.execute(query="q")

    target = tool_manager_service.knowledge_client.search.call_args.args[0]
    assert target.embedder_connection == {"oci_region": "eu-frankfurt-1"}
    assert target.llm_connection == {"aws_region_name": "eu-west-1"}
    assert target.embedder_main_secret_argument == "oci_key"
    assert target.llm_main_secret_argument == "oci_key"
