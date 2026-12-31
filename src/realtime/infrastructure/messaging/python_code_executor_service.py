import asyncio
import uuid
from typing import Any

from core import config
from domain.ports.i_python_code_executor_service import IPythonCodeExecutorService
from domain.ports.i_redis_messaging_service import IRedisMessagingService
from foundation.transport.http import ClientError
from loguru import logger
from pydantic import ValidationError
from src.shared.models import (
    CodeResultData,
    CodeResultRecipient,
    CodeTaskData,
    ExecutionRequest,
    PythonCodeData,
    StorageCredentials,
    sandbox_scope,
)
from src.shared.redis_keys import code_result_channel
from src.shared.sandbox_errors import SandboxError
from utils.singleton_meta import SingletonMeta

from infrastructure.sandbox.sandbox_client import SandboxClient


class PythonCodeExecutorService(IPythonCodeExecutorService, metaclass=SingletonMeta):
    def __init__(self, redis_service: IRedisMessagingService, sandbox_client: SandboxClient):
        self.redis_service = redis_service
        self.sandbox_client = sandbox_client
        self._result_channel = code_result_channel(
            config.CODE_RESULT_CHANNEL, CodeResultRecipient.REALTIME
        )
        self._pending: dict[str, asyncio.Future[dict]] = {}

    async def listen_for_results(self) -> None:
        """Hand each result on realtime's own channel to the execution waiting for it.

        One subscription serves every execution of this process. Runs until the
        subscription breaks; the caller restarts it. Executions waiting meanwhile keep
        waiting, bounded by the sandbox status checks and the result backstop.
        """
        pubsub = await self.redis_service.async_subscribe(self._result_channel)
        try:
            async for message in pubsub.listen():
                if message["type"] == "message":
                    self._resolve(message["data"])
        finally:
            await pubsub.aclose()

    def _resolve(self, data: str) -> None:
        try:
            result = CodeResultData.model_validate_json(data)
        except ValidationError:
            # Never the error itself: it quotes the payload, the code's output included.
            logger.warning("Dropped a code result that does not parse")
            return
        future = self._pending.get(result.execution_id)
        if future is not None and not future.done():
            future.set_result(result.model_dump())

    async def run_code(
        self,
        python_code_data: PythonCodeData,
        inputs: dict[str, Any],
        additional_global_kwargs: dict[str, Any] | None = None,
        storage_credentials: StorageCredentials | None = None,
    ) -> dict:
        additional_global_kwargs = additional_global_kwargs or {}
        code = python_code_data.code
        entrypoint = python_code_data.entrypoint

        global_kwargs = python_code_data.global_kwargs or {}

        merged_global_kwargs = {
            **global_kwargs,
            **additional_global_kwargs,
        }
        if python_code_data.org_id is not None:
            merged_global_kwargs["org_id"] = python_code_data.org_id

        unique_task_id = str(uuid.uuid4())
        try:
            code_task_data = CodeTaskData(
                venv_id=python_code_data.venv_id,
                system_venv=python_code_data.system_venv,
                code=code,
                execution_id=unique_task_id,
                entrypoint=entrypoint,
                func_kwargs=inputs,
                global_kwargs=merged_global_kwargs,
                use_storage=python_code_data.use_storage,
                storage_allowed_paths=python_code_data.storage_allowed_paths,
                storage_org_prefix=python_code_data.storage_org_prefix,
                org_id=python_code_data.org_id,
                storage_credentials=storage_credentials,
                secrets=python_code_data.secrets,
                execution_timeout=python_code_data.execution_timeout,
            )
        except ValidationError:
            # Never log or return `error` itself: pydantic's ValidationError
            # repr embeds the full constructor input, `secrets` included
            # (sealed, but still not for logs -- see CodeTaskData.log_summary(),
            # which exists for exactly this reason).
            logger.error(
                "Invalid storage scope for code execution (execution_id={})", unique_task_id
            )
            return _failed_result(
                unique_task_id,
                code="invalid_storage_scope",
                detail="Invalid storage scope for code execution.",
            )

        # Registered before submitting, so a result that arrives at once is not missed.
        result: asyncio.Future[dict] = asyncio.get_running_loop().create_future()
        self._pending[unique_task_id] = result
        try:
            await self.sandbox_client.submit(_execution_request(code_task_data))
            logger.info("Waiting for code_results")
            return await self.sandbox_client.wait_for_result(
                unique_task_id, result, backstop=config.REALTIME_CODE_RESULT_TIMEOUT
            )
        except (SandboxError, ClientError) as error:
            # The class name only: the message is for the user, who gets it as the error's detail.
            logger.error(
                "Code execution failed (execution_id={}, {})",
                unique_task_id,
                type(error).__name__,
            )
            return _failed_result(
                unique_task_id,
                code=error.code if isinstance(error, SandboxError) else "server_error",
                detail=str(error),
            )
        finally:
            self._pending.pop(unique_task_id, None)


def _failed_result(execution_id: str, *, code: str, detail: str) -> dict:
    """A result for an execution the sandbox never ran, the failure as its `error`."""
    return CodeResultData(
        execution_id=execution_id,
        stderr="",
        stdout="",
        returncode=1,
        error={"code": code, "detail": detail},
    ).model_dump()


def _execution_request(code_task_data: CodeTaskData) -> ExecutionRequest:
    storage_credentials = code_task_data.storage_credentials
    return ExecutionRequest(
        execution_id=code_task_data.execution_id,
        session_id=code_task_data.session_id,
        code=code_task_data.code,
        entrypoint=code_task_data.entrypoint,
        global_kwargs=code_task_data.global_kwargs or {},
        func_kwargs=code_task_data.func_kwargs or {},
        secrets=code_task_data.secrets,
        venv_id=code_task_data.venv_id,
        system_venv=code_task_data.system_venv,
        use_storage=code_task_data.use_storage,
        storage_allowed_paths=code_task_data.storage_allowed_paths or [],
        storage_org_prefix=code_task_data.storage_org_prefix,
        storage_credentials=(
            storage_credentials.model_dump() if storage_credentials is not None else None
        ),
        timeout=code_task_data.execution_timeout,
        reply_to=CodeResultRecipient.REALTIME,
        scope=sandbox_scope(code_task_data.org_id),
    )
