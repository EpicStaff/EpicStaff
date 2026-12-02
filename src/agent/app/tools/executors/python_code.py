from __future__ import annotations

import uuid

from foundation.schemas import ErrorDetailSchema
from foundation.transport.http import ClientError
from loguru import logger
from pydantic import ValidationError

from app.sandbox.client import SandboxClient
from shared.models.agent_service import ToolResult
from shared.models.storage_scope import StorageCredentials
from shared.models.tools import CodeResultData, CodeTaskData, PythonCodeToolData
from shared.sandbox_errors import SANDBOX_SERVER_ERROR_MESSAGE, SandboxError


class PythonCodeToolExecutor:
    """Executes a Python-code tool via the sandbox service.

    Storage wiring (use_storage, storage_allowed_paths, storage_org_prefix,
    session_id) is carried on ``data.python_code``, populated Django-side
    per graph/session.
    """

    def __init__(
        self,
        sandbox: SandboxClient,
        data: PythonCodeToolData,
        storage_credentials: StorageCredentials | None = None,
    ) -> None:
        self._sandbox = sandbox
        self._data = data
        self._storage_credentials = storage_credentials

    async def __call__(self, args: dict) -> ToolResult:
        python_code = self._data.python_code

        # `global_kwargs` is author-editable and reaches the code as globals(),
        # where tools read `org_id` and `session_id`. The typed values are
        # resolved on the Django side, so they must win over a same-named key
        # here (the crew's RunPythonCodeService does the same).
        global_kwargs = python_code.global_kwargs
        if python_code.org_id is not None:
            global_kwargs = {**(global_kwargs or {}), "org_id": python_code.org_id}
        if python_code.session_id is not None:
            global_kwargs = {**(global_kwargs or {}), "session_id": python_code.session_id}

        execution_id = str(uuid.uuid4())
        try:
            task = CodeTaskData(
                venv_id=python_code.venv_id,
                system_venv=python_code.system_venv,
                code=python_code.code,
                execution_id=execution_id,
                entrypoint=python_code.entrypoint,
                func_kwargs=args,
                global_kwargs=global_kwargs,
                use_storage=python_code.use_storage,
                storage_allowed_paths=python_code.storage_allowed_paths,
                storage_org_prefix=python_code.storage_org_prefix,
                session_id=python_code.session_id,
                org_id=python_code.org_id,
                secrets=python_code.secrets,
                storage_credentials=self._storage_credentials,
                execution_timeout=python_code.execution_timeout,
            )
        except ValidationError:
            # Never log or return `error` itself: ValidationError's repr embeds
            # the constructor input, including `secrets` and `storage_credentials`.
            logger.error(
                "Invalid storage scope for code execution (execution_id={})",
                execution_id,
            )
            return ToolResult(
                tool_call_id="",
                content="Invalid storage scope for code execution.",
                is_error=True,
            )

        try:
            result = await self._sandbox.submit(task)
        except (SandboxError, ClientError, ConnectionError) as error:
            # All carry a message fit for the transcript: the sandbox client never puts
            # the request (and its secrets) into one, and a ConnectionError here is the
            # client's own "stopped" or "listener failed" notice.
            return ToolResult(tool_call_id="", content=str(error), is_error=True)

        if result.error is not None:
            return ToolResult(tool_call_id="", content=_error_detail(result), is_error=True)

        if result.returncode != 0 or result.stderr:
            return ToolResult(
                tool_call_id="",
                content=result.stderr or result.stdout or "Sandbox returned non-zero",
                is_error=True,
            )

        return ToolResult(
            tool_call_id="",
            content=result.result_data or "",
            is_error=False,
        )


def _error_detail(result: CodeResultData) -> str:
    # The code's own stderr first, then the sandbox's detail; a malformed error is logged,
    # never shown.
    try:
        detail = ErrorDetailSchema.model_validate(result.error).detail
    except ValidationError:
        logger.warning("Code result {} has an error without code and detail", result.execution_id)
        detail = SANDBOX_SERVER_ERROR_MESSAGE
    return f"{result.stderr}\n{detail}" if result.stderr else detail
