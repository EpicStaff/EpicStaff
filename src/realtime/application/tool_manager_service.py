from domain.models.realtime_tool import RealtimeTool
from domain.ports.i_chat_mode_controller import IChatModeController
from domain.ports.i_python_code_executor_service import IPythonCodeExecutorService
from domain.services.wake_word import effective_wake_word
from loguru import logger
from src.shared.knowledge.client import KnowledgeClient
from src.shared.models import (
    PythonCodeToolData,
    RealtimeAgentChatData,
)
from tool_executors import (
    BaseToolExecutor,
    KnowledgeSearchToolExecutor,
    PythonCodeToolExecutor,
)
from tool_executors.stop_agent_tool_executor import StopAgentToolExecutor
from utils.singleton_meta import SingletonMeta


class ToolManagerService(metaclass=SingletonMeta):
    def __init__(
        self,
        python_code_executor_service: IPythonCodeExecutorService,
        knowledge_client: KnowledgeClient,
    ):
        self.knowledge_client = knowledge_client
        self.python_code_executor_service = python_code_executor_service
        self.connection_tool_executors: dict[str, list[BaseToolExecutor]] = {}

    def register_tools_from_rt_agent_chat_data(
        self,
        realtime_agent_chat_data: RealtimeAgentChatData,
        chat_mode_controller: IChatModeController | None = None,
    ) -> None:
        connection_key = realtime_agent_chat_data.connection_key
        self.connection_tool_executors[connection_key] = []

        # The stop tool puts the agent back to waiting for its wake word, so it is
        # offered only where a wake word can wake it again. The phone path
        # (voice_call_service) passes no controller, so a call never gets the stop tool.
        if chat_mode_controller is not None and effective_wake_word(realtime_agent_chat_data):
            stop_agent_tool_executor = StopAgentToolExecutor(
                stop_prompt=realtime_agent_chat_data.stop_prompt,
                chat_mode_controller=chat_mode_controller,
            )
            self.connection_tool_executors[connection_key].append(stop_agent_tool_executor)

        if (
            realtime_agent_chat_data.knowledge_collection_id is not None
            and realtime_agent_chat_data.rag_type_id is not None
        ):
            rag_search_config = None
            if realtime_agent_chat_data.rag_search_config:
                rag_search_config = realtime_agent_chat_data.rag_search_config.model_dump()

            knowledge_tool_executor = KnowledgeSearchToolExecutor(
                knowledge_collection_id=realtime_agent_chat_data.knowledge_collection_id,
                rag_type_id=realtime_agent_chat_data.rag_type_id,
                rag_search_config=rag_search_config,
                knowledge_client=self.knowledge_client,
                rag_embedder_api_key=realtime_agent_chat_data.rag_embedder_api_key,
                rag_llm_api_key=realtime_agent_chat_data.rag_llm_api_key,
                rag_embedder_extra_headers=realtime_agent_chat_data.rag_embedder_extra_headers,
                rag_llm_extra_headers=realtime_agent_chat_data.rag_llm_extra_headers,
                rag_embedder_connection=realtime_agent_chat_data.rag_embedder_connection,
                rag_embedder_parameters=realtime_agent_chat_data.rag_embedder_parameters,
                rag_llm_connection=realtime_agent_chat_data.rag_llm_connection,
                rag_llm_parameters=realtime_agent_chat_data.rag_llm_parameters,
                rag_embedder_main_secret_argument=(
                    realtime_agent_chat_data.rag_embedder_main_secret_argument
                ),
                rag_llm_main_secret_argument=realtime_agent_chat_data.rag_llm_main_secret_argument,
                org_id=realtime_agent_chat_data.org_id,
            )
            self.connection_tool_executors[connection_key].append(knowledge_tool_executor)

        for base_tool_data in realtime_agent_chat_data.tools:
            tool_data = base_tool_data.data
            if isinstance(tool_data, PythonCodeToolData):
                tool_executor = PythonCodeToolExecutor(
                    python_code_tool_data=tool_data,
                    python_code_executor_service=self.python_code_executor_service,
                    # The chat's account is minted for its tools that use storage, each
                    # carrying its key; any other tool gets no storage.
                    storage_credentials=(
                        realtime_agent_chat_data.storage_credentials
                        if tool_data.python_code.storage_access_key is not None
                        else None
                    ),
                )
            else:
                logger.warning(
                    "Unsupported tool data type {} for tool {} — realtime service has no executor, skipping.",
                    type(tool_data),
                    base_tool_data.unique_name,
                )
                continue
            self.connection_tool_executors[connection_key].append(tool_executor)

    async def get_realtime_tool_models(self, connection_key: str) -> list[RealtimeTool]:
        realtime_tool_models: list[RealtimeTool] = []
        for executor in self.connection_tool_executors[connection_key]:
            rt_tool_model = await executor.get_realtime_tool_model()
            realtime_tool_models.append(rt_tool_model)

        return realtime_tool_models

    async def execute(self, connection_key: str, tool_name: str, call_arguments: dict):
        for executor in self.connection_tool_executors[connection_key]:
            if executor.tool_name == tool_name:
                return await executor.execute(**call_arguments)

        return f"{tool_name} not found"
