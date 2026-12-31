"""HTTP intake client for the sandbox code-execution service.

django_app submits a code execution over HTTP (`POST /executions`) and receives
its result back on its own Redis result channel, unchanged. The request body mirrors
the sandbox's own submit schema: the venv is addressed by `venv_id` or, for
built-in code, by `system_venv` (neither means the sandbox's default venv), and the storage credentials django mints for the run
are handed over here -- the sandbox mints none of its own and rejects a storage
execution that arrives without them.
"""

from typing import Any

from django.conf import settings
from foundation.transport.http import Client
from src.shared.models import CodeResultRecipient, CodeTaskData, sandbox_scope


class SandboxExecutionClient(Client):
    """Submits code executions to the sandbox HTTP intake."""

    def __init__(
        self,
        base_url: str | None = None,
        timeout: float | None = None,
        **httpx_options,
    ):
        super().__init__(
            base_url=base_url or f"http://{settings.SANDBOX_HOST}:{settings.SANDBOX_PORT}",
            timeout=timeout if timeout is not None else settings.SANDBOX_CLIENT_TIMEOUT,
            **httpx_options,
        )

    def submit(self, code_task_data: CodeTaskData) -> dict:
        """Hand one execution to the sandbox and return its acceptance payload.

        Raises:
            ClientError: The sandbox was unreachable, timed out, or rejected the
                submission. Nothing arrives on the result channel.
        """
        response = self.post(url="/executions", json=_submit_body(code_task_data))
        return response.json()


def _submit_body(code_task_data: CodeTaskData) -> dict[str, Any]:
    """Render a `CodeTaskData` as the intake's request body.

    The intake types `global_kwargs`, `func_kwargs` and `storage_allowed_paths` as
    containers with an empty default, so the optional ones are sent empty rather
    than null. `timeout` carries the code's own execution timeout; None lets the
    sandbox apply its default.
    """
    storage_credentials = code_task_data.storage_credentials
    return {
        "execution_id": code_task_data.execution_id,
        "session_id": code_task_data.session_id,
        "code": code_task_data.code,
        "entrypoint": code_task_data.entrypoint,
        "global_kwargs": code_task_data.global_kwargs or {},
        "func_kwargs": code_task_data.func_kwargs or {},
        "secrets": code_task_data.secrets,
        "venv_id": code_task_data.venv_id,
        "system_venv": code_task_data.system_venv,
        "use_storage": code_task_data.use_storage,
        "storage_allowed_paths": code_task_data.storage_allowed_paths or [],
        "storage_org_prefix": code_task_data.storage_org_prefix,
        "storage_credentials": (
            storage_credentials.model_dump() if storage_credentials is not None else None
        ),
        "timeout": code_task_data.execution_timeout,
        # The result comes back on django_app's own channel (`code_results_handler`).
        "reply_to": CodeResultRecipient.DJANGO,
        "scope": sandbox_scope(code_task_data.org_id),
    }
