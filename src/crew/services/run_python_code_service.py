import asyncio
import uuid
from functools import partial
from typing import Any

import settings
from clients.sandbox import SandboxClient
from foundation.schemas import ErrorDetailSchema
from loguru import logger
from models.state import State
from pydantic import ValidationError
from services.graph.events import StopEvent, until_stopped
from services.graph.exceptions import PublicError
from services.redis_service import AsyncPubsubSubscriber, RedisService
from src.shared.bench_log import BENCH_LEVEL
from src.shared.models import (
    CodeResultData,
    CodeResultRecipient,
    ExecutionRequest,
    PythonCodeData,
    sandbox_scope,
)
from src.shared.models.storage_scope import StorageCredentials
from src.shared.redis_keys import code_result_channel
from src.shared.sandbox_answers import stderr_with_failure
from src.shared.sandbox_errors import (
    SandboxError,
    SandboxExecutionLostError,
    SandboxResultTimeoutError,
)
from utils.singleton_meta import SingletonMeta

# Matches the sandbox's own timeout exit code, so callers need no new branch.
TIMEOUT_RETURNCODE = 124


def build_state_globals(state: State) -> dict[str, Any]:
    """Build the `state` global that user Python code can read in the sandbox."""
    return {
        "state": {
            "variables": state["variables"].model_dump(),
            "state_history": state["state_history"],
        }
    }


class RunPythonCodeService(metaclass=SingletonMeta):
    # sandbox_client is Optional only so the singleton's other construction sites
    # (CDT subgraphs do `RunPythonCodeService(redis_service=...)`) stay valid; the
    # real client is injected once in main.py at startup, before any run_code call.
    def __init__(self, redis_service: RedisService, sandbox_client: SandboxClient | None = None):
        self.redis_service = redis_service
        self.sandbox_client = sandbox_client
        self._result_channel = code_result_channel(
            settings.CODE_RESULT_CHUNNEL, CodeResultRecipient.CREW
        )
        self._pending_results: dict[str, asyncio.Future[dict[str, Any]]] = {}

    async def subscribe_to_results(self) -> None:
        """Subscribe to crew's code-result channel; call once at startup, after Redis connects.

        `run_code` relies on this one subscription for every execution, so a failure
        here must stop crew rather than leave every execution to time out.
        """
        await self.redis_service.asubscribe(
            self._result_channel,
            subscriber=AsyncPubsubSubscriber(self._on_result_message),
        )

    async def run_code(
        self,
        python_code_data: PythonCodeData,
        inputs: dict[str, Any],
        additional_global_kwargs: dict[str, Any] | None = None,
        stop_event: StopEvent | None = None,
        storage_credentials: StorageCredentials | None = None,
    ) -> dict[str, Any]:
        """Submit the code to the sandbox and wait for its result on crew's result channel.

        The submission goes over HTTP; the sandbox publishes the result to
        crew's own result channel, which only crew reads, and the one subscription made
        by `subscribe_to_results` hands each result to the execution waiting for it.
        Every way the execution can fail without a result -- the sandbox stayed full,
        refused it, lost it, or became unreachable -- returns a synthesized
        CodeResultData with returncode 1, an empty stderr and the failure as its
        `error` (the SandboxError's code and message). No result within
        settings.CODE_RESULT_TIMEOUT (None waits as long as the sandbox still has the
        execution) returns returncode TIMEOUT_RETURNCODE, with the failure as its `error`
        too. Callers read a failure with `sandbox_failure` first, then the returncode for
        a failure of the code itself.

        Raises:
            StopSession: `stop_event` was set while submitting or waiting for the result;
                the submit or the wait is cancelled.
        """
        additional_global_kwargs = additional_global_kwargs or {}
        global_kwargs = python_code_data.global_kwargs or {}
        merged_global_kwargs = {
            **global_kwargs,
            **additional_global_kwargs,
        }
        if python_code_data.org_id is not None:
            merged_global_kwargs["org_id"] = python_code_data.org_id
        if python_code_data.session_id is not None:
            merged_global_kwargs["session_id"] = python_code_data.session_id

        execution_id = str(uuid.uuid4())
        execution_request = ExecutionRequest(
            execution_id=execution_id,
            session_id=python_code_data.session_id,
            code=python_code_data.code,
            entrypoint=python_code_data.entrypoint,
            global_kwargs=merged_global_kwargs,
            func_kwargs=inputs,
            secrets=python_code_data.secrets,
            venv_id=python_code_data.venv_id,
            system_venv=python_code_data.system_venv,
            use_storage=python_code_data.use_storage,
            storage_allowed_paths=python_code_data.storage_allowed_paths or [],
            storage_org_prefix=python_code_data.storage_org_prefix,
            storage_credentials=(
                storage_credentials.model_dump() if storage_credentials is not None else None
            ),
            timeout=python_code_data.execution_timeout,
            reply_to=CodeResultRecipient.CREW,
            # From the org id crew got from Django, never from the code's globals.
            scope=sandbox_scope(python_code_data.org_id),
        )

        # Registered before submitting, so a result that arrives at once is not missed.
        result_future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending_results[execution_id] = result_future
        try:
            # A full sandbox is retried for up to its queue timeout; a stop must not wait that out.
            submitting = self.sandbox_client.submit(
                execution_request,
                on_rejected=partial(_log_rejected, python_code_data.session_id, execution_id),
            )
            await until_stopped(submitting, stop_event)
            logger.log(
                BENCH_LEVEL,
                "bench {checkpoint}",
                checkpoint="sandbox_dispatched",
                session_id=python_code_data.session_id,
                execution_id=execution_id,
            )
            logger.debug("Waiting for code result {}", execution_id)
            return await self.sandbox_client.wait_for_result(
                execution_id,
                until_stopped(result_future, stop_event),
                backstop=settings.CODE_RESULT_TIMEOUT,
            )
        except SandboxResultTimeoutError as error:
            logger.error(
                "No code result for execution ID {} after {} seconds; giving up.",
                execution_id,
                settings.CODE_RESULT_TIMEOUT,
            )
            return _failed_result(execution_id, TIMEOUT_RETURNCODE, error)
        except SandboxError as error:
            if isinstance(error, SandboxExecutionLostError):
                logger.log(
                    BENCH_LEVEL,
                    "bench {checkpoint}",
                    checkpoint="sandbox_lost",
                    session_id=python_code_data.session_id,
                    execution_id=execution_id,
                )
            # The class name only: the message is for the user, who gets it as the error's detail.
            logger.error("Code execution {} failed ({})", execution_id, type(error).__name__)
            return _failed_result(execution_id, 1, error)
        finally:
            self._pending_results.pop(execution_id, None)

    async def _on_result_message(self, message: dict[str, Any]) -> None:
        try:
            code_result_data = CodeResultData.model_validate_json(message["data"])
        except ValidationError:
            # Never log the payload: it carries the user code's output.
            logger.error("Dropped an unparseable message on {}", self._result_channel)
            return
        result_future = self._pending_results.get(code_result_data.execution_id)
        if result_future is None or result_future.done():
            return
        result_future.set_result(code_result_data.model_dump())


def _log_rejected(
    session_id: int | None, execution_id: str, attempt: int, retry_after_s: float
) -> None:
    logger.log(
        BENCH_LEVEL,
        "bench {checkpoint}",
        checkpoint="sandbox_rejected",
        session_id=session_id,
        execution_id=execution_id,
        attempt=attempt,
        retry_after_s=round(retry_after_s, 3),
    )


def streamed_execution_data(
    code_result: dict[str, Any], failure: ErrorDetailSchema | None
) -> dict[str, Any]:
    """Return the code result as the running-graph UI expects it in a python message.

    The UI shows its Error section from `error` as a string, so a `{code, detail}` dict
    there would render an empty block. `stderr` carries the shown text instead: the code's
    own stderr, then `failure` (the result's `sandbox_failure`) on the line after it.
    `error` is left out.
    """
    shown = {key: value for key, value in code_result.items() if key != "error"}
    if failure is not None:
        shown["stderr"] = stderr_with_failure(code_result["stderr"], failure)
    return shown


def raise_for_failed_run(
    code_result: dict[str, Any],
    failure: ErrorDetailSchema | None,
    error_class: type[PublicError],
    *,
    subject: str | None = None,
    returncode_error_class: type[PublicError] | None = None,
) -> None:
    """Raise for a run that failed; return quietly for one that didn't.

    A run the sandbox failed raises `error_class` with the sandbox's own `code` (e.g.
    `isolation_unavailable`) and `detail`; a run the code itself failed raises
    `returncode_error_class` (default `error_class`) with the code's stderr.

    Args:
        failure: The result's `sandbox_failure`, read once by the caller.
        subject: Leads the message, as `"<subject>: <detail or stderr>"`.
    """
    prefix = f"{subject}: " if subject else ""
    if failure is not None:
        raise error_class(f"{prefix}{failure.detail}", code=failure.code)
    if code_result["returncode"] != 0:
        raise (returncode_error_class or error_class)(f"{prefix}{code_result['stderr']}")


def _failed_result(execution_id: str, returncode: int, error: SandboxError) -> dict[str, Any]:
    """A result for an execution the sandbox never produced one for."""
    return CodeResultData(
        execution_id=execution_id,
        returncode=returncode,
        stdout="",
        stderr="",
        result_data=None,
        error=ErrorDetailSchema(code=error.code, detail=str(error)).model_dump(
            include={"code", "detail"}
        ),
    ).model_dump()
