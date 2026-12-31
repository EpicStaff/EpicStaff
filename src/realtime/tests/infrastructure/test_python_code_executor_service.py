"""realtime hands a code execution to the sandbox over HTTP and correlates the
result that comes back on its own Redis result channel. The HTTP intake is the real
client over a mock transport (`RecordingSandboxIntake`), so the body asserted
here is the body that would go on the wire."""

import asyncio

import httpx
import pytest
import pytest_asyncio

from core import config
from domain.ports.i_redis_messaging_service import IRedisMessagingService
from infrastructure.messaging.python_code_executor_service import (
    PythonCodeExecutorService,
)
from infrastructure.sandbox import sandbox_client as sandbox_client_module
from src.shared.models import CodeResultData, PythonCodeData
from tests.fixtures import AnsweringResultSubscription, RecordingSandboxIntake
from utils.singleton_meta import SingletonMeta


class FakeRedisMessagingService(IRedisMessagingService):
    """Answers the result subscription with a result for the submitted task, or
    with nothing at all when `answers` is False (the result never arrives)."""

    def __init__(self, intake: RecordingSandboxIntake, answers: bool = True):
        self.intake = intake
        self.answers = answers
        self.published: list[tuple[str, object]] = []
        self.subscribed_channels: list[str] = []
        self.subscriptions: list[AnsweringResultSubscription] = []

    async def async_subscribe(self, channel: str):
        self.subscribed_channels.append(channel)
        pubsub = AnsweringResultSubscription(self.intake, self.answers)
        self.subscriptions.append(pubsub)
        return pubsub

    async def async_publish(self, channel: str, message: object) -> None:
        self.published.append((channel, message))


@pytest.fixture(autouse=True)
def reset_singleton():
    """Drop only this service's instance; clearing the whole dict would orphan
    module-level singletons that `api.main` holds (see test_voice_stream_handler)."""
    SingletonMeta._instances.pop(PythonCodeExecutorService, None)
    yield
    SingletonMeta._instances.pop(PythonCodeExecutorService, None)


@pytest.fixture
def fake_redis_service(sandbox_intake):
    yield FakeRedisMessagingService(sandbox_intake)


@pytest_asyncio.fixture
async def executor(fake_redis_service, sandbox_intake, listening):
    yield listening(PythonCodeExecutorService(fake_redis_service, sandbox_intake.client()))


def build_python_code_data(**overrides) -> PythonCodeData:
    fields = {
        "code": "def main(): return 'ok'",
        "entrypoint": "main",
    }
    fields.update(overrides)
    return PythonCodeData(**fields)


def submitted_task(sandbox_intake: RecordingSandboxIntake) -> dict:
    assert len(sandbox_intake.bodies) == 1
    return sandbox_intake.bodies[0]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("org_id", "code_globals", "caller_globals", "expected_globals", "expected_scope"),
    [
        (42, {}, None, {"org_id": 42}, "42"),
        (None, {}, None, {}, None),
        (7, {"graph_id": 3, "api_key": "key"}, {"session_id": 11}, {"graph_id": 3, "api_key": "key", "session_id": 11, "org_id": 7}, "7"),
        # The resolved org always wins: tools send it as X-Organization-Id to Django,
        # and the sandbox counts the execution against that organization's share.
        (7, {"org_id": 999}, {"org_id": 998}, {"org_id": 7}, "7"),
    ],
    ids=["org", "no-org", "kept-globals", "org-cannot-be-spoofed"],
)
async def test_code_task_carries_the_org_into_the_sandbox(
    executor, sandbox_intake, org_id, code_globals, caller_globals, expected_globals, expected_scope
):
    python_code_data = build_python_code_data(org_id=org_id, global_kwargs=code_globals)

    result = await executor.run_code(python_code_data, inputs={"query": "hello"}, additional_global_kwargs=caller_globals)

    task = submitted_task(sandbox_intake)
    assert (task["global_kwargs"], task["func_kwargs"]) == (expected_globals, {"query": "hello"})
    assert task["scope"] == expected_scope
    assert result["result_data"] == "ok"


@pytest.mark.asyncio
async def test_submitted_body_is_the_intake_contract(executor, sandbox_intake):
    python_code_data = build_python_code_data(
        venv_id=17, code="def main(**kw): return kw", secrets={"API_KEY": "sk-live-123"}
    )

    result = await executor.run_code(python_code_data, inputs={"query": "hello"})

    task = submitted_task(sandbox_intake)
    assert task == {
        "execution_id": result["execution_id"],
        "session_id": None,
        "code": "def main(**kw): return kw",
        "entrypoint": "main",
        "global_kwargs": {},
        "func_kwargs": {"query": "hello"},
        "secrets": {"API_KEY": "sk-live-123"},
        "venv_id": 17,
        "system_venv": None,
        "use_storage": False,
        "storage_allowed_paths": [],
        "storage_org_prefix": None,
        "storage_credentials": None,
        "timeout": None,
        "reply_to": "realtime",
        "scope": None,
    }


@pytest.mark.asyncio
async def test_venv_id_is_null_when_the_code_declares_none(executor, sandbox_intake):
    """None addresses the sandbox's default venv; an omitted venv_id used to be
    the only thing realtime ever sent, so every run landed there."""
    await executor.run_code(build_python_code_data(), inputs={})

    assert submitted_task(sandbox_intake)["venv_id"] is None


@pytest.mark.asyncio
async def test_system_venv_reaches_the_sandbox(executor, sandbox_intake):
    """A built-in tool names the sandbox's own venv instead of a venv id."""
    await executor.run_code(build_python_code_data(system_venv="builtin_tools"), inputs={})

    assert submitted_task(sandbox_intake)["system_venv"] == "builtin_tools"


@pytest.mark.asyncio
async def test_the_code_execution_does_not_go_over_redis(executor, fake_redis_service):
    await executor.run_code(build_python_code_data(), inputs={})

    assert fake_redis_service.published == []
    assert fake_redis_service.subscribed_channels == [f"{config.CODE_RESULT_CHANNEL}:realtime"]


@pytest.mark.asyncio
async def test_rejected_submit_fails_the_run_instead_of_waiting_for_a_result(
    sandbox_intake, listening
):
    """No result will ever arrive for a submission the sandbox refused, so the
    correlation loop must not be entered at all."""
    sandbox_intake.status_code = 500
    redis_service = FakeRedisMessagingService(sandbox_intake)
    executor = listening(PythonCodeExecutorService(redis_service, sandbox_intake.client()))

    result = await asyncio.wait_for(
        executor.run_code(build_python_code_data(), inputs={}), timeout=5
    )

    assert result["returncode"] == 1
    assert result["error"] == {
        "code": "server_error",
        "detail": "The code couldn't run because of a server error.",
    }
    assert result["stderr"] == ""
    assert result["stdout"] == ""


@pytest.mark.asyncio
async def test_unreachable_sandbox_fails_the_run(
    sandbox_intake, captured_log_messages, listening
):
    """A connect error carries the request -- and its secrets -- so neither the log
    nor the error may carry its text."""

    def refuse(request):
        raise httpx.ConnectError("connection refused", request=request)

    client = sandbox_intake.client(transport=httpx.MockTransport(refuse))
    executor = listening(
        PythonCodeExecutorService(FakeRedisMessagingService(sandbox_intake), client)
    )

    result = await asyncio.wait_for(
        executor.run_code(
            build_python_code_data(secrets={"API_KEY": "sk-live-SENTINEL"}), inputs={}
        ),
        timeout=5,
    )

    assert result["returncode"] == 1
    assert result["error"] == {
        "code": "sandbox_unreachable",
        "detail": "The code couldn't run because of a server error.",
    }
    assert result["stderr"] == ""
    assert "sk-live-SENTINEL" not in "".join(captured_log_messages)
    assert "SandboxUnreachableError" in "".join(captured_log_messages)


@pytest.mark.asyncio
async def test_a_sandbox_that_stays_full_fails_the_run_as_overloaded(sandbox_intake, listening):
    sandbox_intake.status_code = 503
    executor = listening(
        PythonCodeExecutorService(FakeRedisMessagingService(sandbox_intake), sandbox_intake.client())
    )

    result = await asyncio.wait_for(
        executor.run_code(build_python_code_data(), inputs={}), timeout=5
    )

    assert result["returncode"] == 1
    assert result["error"] == {
        "code": "overloaded",
        "detail": "The server was too busy to run the code in time.",
    }
    assert result["stderr"] == ""


@pytest.fixture
def fast_status_checks(monkeypatch):
    monkeypatch.setattr(sandbox_client_module, "STATUS_POLL_INTERVAL_SECONDS", 0.01)


@pytest.mark.asyncio
async def test_execution_the_sandbox_lost_fails_the_run(
    sandbox_intake, fast_status_checks, listening
):
    """No result will ever arrive for an execution the sandbox no longer has."""
    sandbox_intake.loses_executions = True
    executor = listening(
        PythonCodeExecutorService(
            FakeRedisMessagingService(sandbox_intake, answers=False), sandbox_intake.client()
        )
    )

    result = await asyncio.wait_for(
        executor.run_code(build_python_code_data(), inputs={}), timeout=5
    )

    assert result["returncode"] == 1
    assert result["error"] == {
        "code": "execution_lost",
        "detail": "The code couldn't run because of a server error.",
    }
    assert result["stderr"] == ""


@pytest.mark.asyncio
async def test_no_result_within_the_backstop_fails_the_run(sandbox_intake, monkeypatch, listening):
    monkeypatch.setattr(config, "REALTIME_CODE_RESULT_TIMEOUT", 0.05)
    executor = listening(
        PythonCodeExecutorService(
            FakeRedisMessagingService(sandbox_intake, answers=False), sandbox_intake.client()
        )
    )

    result = await asyncio.wait_for(
        executor.run_code(build_python_code_data(), inputs={}), timeout=5
    )

    assert result["returncode"] == 1
    assert result["error"] == {
        "code": "result_timeout",
        "detail": "The code's result didn't arrive in time.",
    }
    assert result["stderr"] == ""


@pytest.mark.asyncio
async def test_one_subscription_serves_concurrent_executions(
    executor, sandbox_intake, fake_redis_service
):
    results = await asyncio.wait_for(
        asyncio.gather(*(executor.run_code(build_python_code_data(), inputs={}) for _ in range(3))),
        timeout=5,
    )

    submitted_ids = sorted(body["execution_id"] for body in sandbox_intake.bodies)
    assert sorted(result["execution_id"] for result in results) == submitted_ids
    assert len(set(submitted_ids)) == 3
    assert len(fake_redis_service.subscriptions) == 1


class UnparseableFirstSubscription(AnsweringResultSubscription):
    async def listen(self):
        yield {"type": "message", "data": "not a result"}
        async for message in super().listen():
            yield message


class UnparseableFirstRedisMessagingService(FakeRedisMessagingService):
    async def async_subscribe(self, channel: str):
        return UnparseableFirstSubscription(self.intake)


@pytest.mark.asyncio
async def test_a_result_that_does_not_parse_is_dropped_and_listening_goes_on(
    sandbox_intake, listening
):
    redis_service = UnparseableFirstRedisMessagingService(sandbox_intake)
    executor = listening(PythonCodeExecutorService(redis_service, sandbox_intake.client()))

    result = await asyncio.wait_for(executor.run_code(build_python_code_data(), inputs={}), timeout=5)

    assert result["result_data"] == "ok"


@pytest.mark.asyncio
async def test_the_subscription_is_closed_when_listening_stops(fake_redis_service, sandbox_intake):
    executor = PythonCodeExecutorService(fake_redis_service, sandbox_intake.client())
    listener = asyncio.create_task(executor.listen_for_results())
    await asyncio.wait_for(executor.run_code(build_python_code_data(), inputs={}), timeout=5)

    listener.cancel()
    await asyncio.gather(listener, return_exceptions=True)

    [subscription] = fake_redis_service.subscriptions
    assert subscription.closed


@pytest.mark.asyncio
@pytest.mark.parametrize("execution_timeout", [42, None], ids=["tool-timeout", "sandbox-default"])
async def test_submission_carries_the_tool_execution_timeout(
    executor, sandbox_intake, execution_timeout
):
    """The code's own timeout reaches the sandbox as the intake's `timeout`; None
    lets the sandbox apply its default."""
    python_code_data = build_python_code_data(execution_timeout=execution_timeout)

    await executor.run_code(python_code_data, inputs={})

    assert submitted_task(sandbox_intake)["timeout"] == execution_timeout
