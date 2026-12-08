"""A failed code run shows the user who failed: their code, or the sandbox.

The code's own failure is its stderr, shown as written under `python_code_failed`. A
failure of the sandbox itself arrives as the result's `error` `{code, detail}`: the error
card shows its `detail` under the sandbox's own `code`, whatever the code wrote to stderr.
An `error` that isn't a valid `{code, detail}` is never shown: the generic server failure
stands in for it. The streamed python message carries the code's stderr followed by the
sandbox's detail as `stderr`, and no `error`, the shape the running-graph UI reads.
"""

import pytest
from dotdict import DotDict

from models.graph_models import ErrorMessageData, PythonMessageData
from services.graph.events import StopEvent
from services.graph.nodes.python_node import PythonNode
from services.graph.nodes.webhook_trigger_node import WebhookTriggerNode
from src.shared.models import PythonCodeData

USER_TRACEBACK = "Traceback (most recent call last):\nNameError: name 'x' is not defined"
ISOLATION_UNAVAILABLE = "This server can't run code safely right now, so the code wasn't run."
SERVER_ERROR = "The code couldn't run because of a server error."
TOO_LARGE = "The function's return value is too big to save."


class FixedResultExecutor:
    def __init__(self, result: dict):
        self._result = result

    async def run_code(
        self,
        python_code_data,
        inputs,
        additional_global_kwargs=None,
        stop_event=None,
        storage_credentials=None,
    ):
        return dict(self._result)


def _state() -> dict:
    return {
        "variables": DotDict({}),
        "state_history": [],
        "system_variables": {},
        "execution_counts": {},
    }


def _python_node(executor) -> PythonNode:
    return PythonNode(
        session_id=1,
        node_name="python",
        stop_event=StopEvent(),
        input_map={},
        output_variable_path=None,
        python_code_executor_service=executor,
        python_code_data=PythonCodeData(code="def main(): pass", entrypoint="main"),
    )


def _webhook_node(executor) -> WebhookTriggerNode:
    return WebhookTriggerNode(
        session_id=1,
        node_name="webhook",
        stop_event=StopEvent(),
        python_code_executor_service=executor,
        python_code_data=PythonCodeData(code="def main(): pass", entrypoint="main"),
    )


def _failed(stderr: str, error) -> dict:
    return {
        "execution_id": "exec-1",
        "returncode": 1,
        "result_data": None,
        "stdout": "",
        "stderr": stderr,
        "error": error,
    }


# (result, expected card (code, detail), expected streamed stderr)
FAILED_RUNS = [
    pytest.param(
        _failed(USER_TRACEBACK, None),
        ("python_code_failed", USER_TRACEBACK),
        USER_TRACEBACK,
        id="code-failed",
    ),
    pytest.param(
        _failed("", {"code": "isolation_unavailable", "detail": ISOLATION_UNAVAILABLE}),
        ("isolation_unavailable", ISOLATION_UNAVAILABLE),
        ISOLATION_UNAVAILABLE,
        id="sandbox-failed",
    ),
    pytest.param(
        _failed("child wrote this", {"code": "result_too_large", "detail": TOO_LARGE}),
        ("result_too_large", TOO_LARGE),
        f"child wrote this\n{TOO_LARGE}",
        id="code-wrote-then-sandbox-failed",
    ),
    pytest.param(
        _failed("", {"code": "venv_failed", "detail": "The venv couldn't be built.", "attr": None}),
        ("venv_failed", "The venv couldn't be built."),
        "The venv couldn't be built.",
        id="error-with-an-extra-field",
    ),
    pytest.param(
        _failed("", {"code": "worker_lost", "reason": "/opt/sandbox/worker.py line 3"}),
        ("server_error", SERVER_ERROR),
        SERVER_ERROR,
        id="malformed-error",
    ),
]


async def _run(build_node, result: dict) -> list:
    streamed = []
    node = build_node(FixedResultExecutor(result))
    with pytest.raises(Exception):
        await node.run(_state(), writer=streamed.append)
    return streamed


@pytest.mark.asyncio
@pytest.mark.parametrize("build_node", [_python_node, _webhook_node], ids=["python", "webhook"])
@pytest.mark.parametrize(("result", "expected_card", "expected_stderr"), FAILED_RUNS)
async def test_a_failed_run_shows_who_failed_on_the_card_and_streams_the_text_as_stderr(
    build_node, result, expected_card, expected_stderr
):
    streamed = await _run(build_node, result)

    cards = [
        (message.message_data.error["code"], message.message_data.error["detail"])
        for message in streamed
        if isinstance(message.message_data, ErrorMessageData)
    ]
    assert cards == [expected_card]
    [execution_data] = [
        message.message_data.python_code_execution_data
        for message in streamed
        if isinstance(message.message_data, PythonMessageData)
    ]
    assert "error" not in execution_data
    assert execution_data["stderr"] == expected_stderr
