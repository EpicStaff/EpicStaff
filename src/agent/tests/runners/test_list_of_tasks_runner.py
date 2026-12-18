"""
Tests for ListOfTasksRunner.

Reuses the lightweight fakes defined for SingleTaskRunner's tests where
possible; otherwise defines minimal task-list-specific fakes.
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock

import pytest
from app.emitters.base import Emitter
from app.emitters.redis_batch import RedisStreamBatchEmitter
from app.exceptions import AgentServiceError, InvalidOutputSchemaError
from app.emitters.redis_tool_events import RedisStreamToolEventEmitter
from app.llm.client import LLMChunk, ToolCallFragment
from app.loop.agent_loop import AgentLoop, DefaultAgentLoop
from app.loop.context import AgentContext
from app.resources.resolver import ResolvedAgent
from app.runners.deps import RunnerDependencies
from app.runners.list_of_tasks import ListOfTasksRunner, format_context_preamble
from app.tools.registry import ToolRegistry
from app.tools.system_tools.structured_output import ANSWER_TOOL
from app.llm.failure_kinds import LlmFailureKind
from app.loop.result import LoopCallFailed, LoopResult
from shared.models.agent_service import (
    AgentRequest,
    AgentSpec,
    ContextAttachment,
    RunType,
    TokenUsage,
    ToolResult,
)
from shared.models.ai_providers import LLMConfigData, LLMData
from tests.cancellation import never_cancelled
from tests.loop.test_default_agent_loop import FakeLLMClient, RecordingStream, text_chunks
from tests.log_capture import capture_logs_at, log_line_starting_with
from tests.runners.test_single_task_runner import RaisingResolver
from tests.secret_sealing import agent_cryptographer

# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class FakeEmitter(Emitter):
    def __init__(self) -> None:
        self.started: list = []
        self.finals: list[LoopResult] = []
        self.errors: list[Exception] = []
        self.warnings: list[str] = []
        self.task_starts: list[tuple[str, int]] = []
        self.task_finishes: list[tuple[str, int, LoopResult]] = []

    async def on_start(self, request) -> None:
        self.started.append(request)

    async def on_chunk(self, chunk: LLMChunk) -> None:
        pass

    async def on_tool_call(self, call: object) -> None:
        pass

    async def on_tool_result(self, result: ToolResult) -> None:
        pass

    async def on_warning(self, message: str) -> None:
        self.warnings.append(message)

    async def on_final(self, result: LoopResult) -> None:
        self.finals.append(result)

    async def on_error(self, error: Exception) -> None:
        self.errors.append(error)

    async def on_task_start(self, task_name: str, task_order: int) -> None:
        self.task_starts.append((task_name, task_order))

    async def on_task_finish(self, task_name: str, task_order: int, result: LoopResult) -> None:
        self.task_finishes.append((task_name, task_order, result))


class ScriptedLoop(AgentLoop):
    """Returns one scripted LoopResult per call, keyed by call order.

    Also records the ``context.messages`` snapshot at call time so tests can
    assert what a task saw (e.g. injected context from a previous task).
    """

    def __init__(self, results: list[LoopResult]) -> None:
        self._results = list(results)
        self.received_messages: list[list[dict]] = []
        self.call_count = 0

    async def run(self, context, tools, emitter, stop) -> LoopResult:
        self.received_messages.append(list(context.messages))
        self.call_count += 1
        return self._results.pop(0)


class FakeResolver:
    """Returns a ResolvedAgent with an empty ToolRegistry (resolved once)."""

    def __init__(self) -> None:
        self.resolve_calls = 0

    async def resolve(
        self,
        agent: AgentSpec,
        request: AgentRequest,
        knowledge_sink=None,
        *,
        is_cancelled,
        register_secret,
    ) -> ResolvedAgent:
        self.resolve_calls += 1
        context = AgentContext(
            agent=agent,
            attachments=[],
            correlation_id=request.correlation_id,
            is_cancelled=is_cancelled,
        )
        return ResolvedAgent(
            agent_id=agent.id,
            context=context,
            tools=ToolRegistry(),
            attachments=[],
        )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _agent_spec() -> AgentSpec:
    return AgentSpec(
        id=12,
        name="researcher",
        instructions="You research topics thoroughly.",
        llm=LLMData(provider="openai", config=LLMConfigData(model="gpt-4o")),
        max_iter=5,
    )


def _request(tasks: list[dict], agents: list[AgentSpec] | None = None) -> AgentRequest:
    return AgentRequest(
        correlation_id="test-corr",
        run_type=RunType.LIST_OF_TASKS,
        agents=agents if agents is not None else [_agent_spec()],
        payload={"tasks": tasks},
    )


def _runner(resolver=None, loop=None) -> ListOfTasksRunner:
    resolver = resolver or FakeResolver()
    loop = loop or ScriptedLoop([])
    deps = RunnerDependencies(resolver=resolver, loop=loop)
    return ListOfTasksRunner(deps)


def _llm_failure() -> LoopCallFailed:
    return LoopCallFailed(kind=LlmFailureKind.RATE_LIMIT, model_name="gpt-4o")


def _result(text: str, stop_reason: str = "completed", **overrides) -> LoopResult:
    defaults = dict(
        final_text=text,
        tool_invocations=0,
        iterations=1,
        stop_reason=stop_reason,
        token_usage=TokenUsage(),
    )
    defaults.update(overrides)
    return LoopResult(**defaults)


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


async def test_two_tasks_run_sequentially_in_order():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A done"), _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.errors == []
    assert len(emitter.finals) == 1
    assert loop.call_count == 2
    assert emitter.task_starts == [("task_a", 0), ("task_b", 1)]


async def test_context_injection_prepends_prior_task_output():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A's answer"), _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B", "context": ["task_a"]},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.errors == []
    task_b_messages = loop.received_messages[1]
    user_message = next(m for m in task_b_messages if m["role"] == "user")
    assert "PREVIOUS TASKS OUTPUTS" in user_message["content"]
    assert "Task 'task_a':" in user_message["content"]
    assert "A's answer" in user_message["content"]
    assert "Do B" in user_message["content"]


async def test_missing_named_context_calls_on_error():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A done"), _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B", "context": ["unknown_task"]},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.errors) == 1
    assert isinstance(emitter.errors[0], AgentServiceError)
    assert emitter.finals == []
    # task_a ran, task_b never invoked the loop because context resolution failed first
    assert loop.call_count == 1


async def test_per_task_output_schema_uses_enforcer():
    from app.tools.system_tools.structured_output import ANSWER_TOOL

    class AnswerToolLoop(AgentLoop):
        def __init__(self, script):
            self._script = list(script)
            self.call_count = 0

        async def run(self, context, tools, emitter, stop) -> LoopResult:
            self.call_count += 1
            args, usage = self._script.pop(0)

            if args is not None and ANSWER_TOOL in {s.name for s in tools.tool_specs()}:
                await tools.execute(ANSWER_TOOL, args)

            return LoopResult(
                final_text="plain text" if args is None else None,
                tool_invocations=1 if args is not None else 0,
                iterations=1,
                stop_reason="completed",
                token_usage=usage,
            )

    schema = {
        "type": "object",
        "properties": {"x": {"type": "string"}},
        "required": ["x"],
    }
    answer_loop = AnswerToolLoop([({"x": "result"}, TokenUsage())])
    emitter = FakeEmitter()
    runner = _runner(loop=answer_loop)
    request = _request([{"name": "task_a", "instructions": "Do A", "output_schema": schema}])

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.errors == []
    final = emitter.finals[0]
    assert json.loads(final.final_text) == {"x": "result"}
    assert final.stop_reason == "schema_satisfied"
    assert final.tasks[0].structured_output == {"x": "result"}


async def test_invalid_schema_on_second_task_fails_after_first_completes():
    """task_a (no schema) completes and emits task_finish; task_b has a bare
    field map schema and fails fast before its loop ever runs."""
    bare_field_map_schema = {"reasoning": {"type": "string", "description": "why"}}
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {
                "name": "task_b",
                "instructions": "Do B",
                "output_schema": bare_field_map_schema,
            },
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.errors) == 1
    assert isinstance(emitter.errors[0], InvalidOutputSchemaError)
    assert emitter.finals == []
    assert [name for name, _, _ in emitter.task_finishes] == ["task_a"]
    # task_b's loop never ran — the invalid schema was rejected before any LLM call
    assert loop.call_count == 1


async def test_mid_sequence_failure_stops_run_and_never_runs_next_task():
    emitter = FakeEmitter()
    failure_result = _result(
        None, stop_reason="llm_error", failure=_llm_failure(), tool_invocations=0
    )
    loop = ScriptedLoop([failure_result, _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.errors) == 1
    assert isinstance(emitter.errors[0], AgentServiceError)
    assert "task_a" in str(emitter.errors[0])
    assert emitter.finals == []
    assert loop.call_count == 1


async def test_failed_task_publishes_the_llm_fact_as_the_agent_error():
    published: list[dict] = []
    client = MagicMock()

    async def capture_publish(stream, fields, maxlen=None, approximate=True, ttl_s=None) -> None:
        published.append(fields)

    client.publish = capture_publish
    emitter = RedisStreamBatchEmitter(
        client=client, result_stream_prefix="agent.results", correlation_id="test-corr", result_stream_ttl_s=60
    )
    fact = 'The provider rejected the API key for model "gpt-4o".'
    loop = ScriptedLoop(
        [
            _result(
                None,
                stop_reason="llm_error",
                failure=LoopCallFailed(kind=LlmFailureKind.AUTH, model_name="gpt-4o"),
            ),
            _result("B done"),
        ]
    )
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await _runner(loop=loop).execute(request, emitter, is_cancelled=never_cancelled)

    (fields,) = published
    assert fields["type"] == "agent.error"
    assert json.loads(fields["payload"])["error"] == {"code": "llm_auth", "detail": fact, "attr": None, "context": None}


async def test_aggregation_sums_usage_and_uses_last_final_text():
    emitter = FakeEmitter()
    usage_a = TokenUsage(prompt_tokens=2, completion_tokens=1, total_tokens=3)
    usage_b = TokenUsage(prompt_tokens=5, completion_tokens=4, total_tokens=9)
    loop = ScriptedLoop(
        [
            _result("A done", iterations=2, tool_invocations=1, token_usage=usage_a),
            _result("B done", iterations=3, tool_invocations=2, token_usage=usage_b),
        ]
    )
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    final = emitter.finals[0]
    assert final.final_text == "B done"
    assert final.iterations == 5
    assert final.tool_invocations == 3
    assert final.token_usage.prompt_tokens == 7
    assert final.token_usage.completion_tokens == 5
    assert final.token_usage.total_tokens == 12

    assert final.tasks is not None
    assert len(final.tasks) == 2

    task_a_summary, task_b_summary = final.tasks
    assert task_a_summary.name == "task_a"
    assert task_a_summary.order == 0
    assert task_a_summary.final_text == "A done"
    assert task_a_summary.iterations == 2
    assert task_a_summary.tool_invocations == 1
    assert task_a_summary.token_usage.prompt_tokens == 2
    assert task_a_summary.token_usage.completion_tokens == 1
    assert task_a_summary.token_usage.total_tokens == 3

    assert task_b_summary.name == "task_b"
    assert task_b_summary.order == 1
    assert task_b_summary.final_text == "B done"
    assert task_b_summary.iterations == 3
    assert task_b_summary.tool_invocations == 2
    assert task_b_summary.token_usage.prompt_tokens == 5
    assert task_b_summary.token_usage.completion_tokens == 4
    assert task_b_summary.token_usage.total_tokens == 9


async def test_on_start_called_exactly_once():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A done"), _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.started) == 1
    assert emitter.started[0] is request


async def test_empty_tasks_list_calls_on_error():
    emitter = FakeEmitter()
    runner = _runner()
    request = _request([])

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.errors) == 1
    assert isinstance(emitter.errors[0], AgentServiceError)
    assert emitter.finals == []


async def test_duplicate_task_names_calls_on_error():
    emitter = FakeEmitter()
    runner = _runner()
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_a", "instructions": "Do A again"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.errors) == 1
    assert isinstance(emitter.errors[0], AgentServiceError)
    assert emitter.finals == []


async def test_on_task_start_fired_once_per_task_with_correct_name_and_order():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("A done"), _result("B done"), _result("C done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
            {"name": "task_c", "instructions": "Do C"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.task_starts == [("task_a", 0), ("task_b", 1), ("task_c", 2)]


async def test_on_task_finish_fired_once_per_successful_task_with_own_result():
    emitter = FakeEmitter()
    usage_a = TokenUsage(prompt_tokens=2, completion_tokens=1, total_tokens=3)
    usage_b = TokenUsage(prompt_tokens=5, completion_tokens=4, total_tokens=9)
    loop = ScriptedLoop(
        [
            _result("A done", iterations=2, tool_invocations=1, token_usage=usage_a),
            _result("B done", iterations=3, tool_invocations=2, token_usage=usage_b),
        ]
    )
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert len(emitter.task_finishes) == 2

    name_a, order_a, result_a = emitter.task_finishes[0]
    assert (name_a, order_a) == ("task_a", 0)
    assert result_a.final_text == "A done"
    assert result_a.token_usage.total_tokens == 3

    name_b, order_b, result_b = emitter.task_finishes[1]
    assert (name_b, order_b) == ("task_b", 1)
    assert result_b.final_text == "B done"
    assert result_b.token_usage.total_tokens == 9


async def test_on_task_finish_not_fired_for_task_after_mid_sequence_failure():
    emitter = FakeEmitter()
    failure_result = _result(
        None, stop_reason="llm_error", failure=_llm_failure(), tool_invocations=0
    )
    loop = ScriptedLoop([failure_result, _result("B done")])
    runner = _runner(loop=loop)
    request = _request(
        [
            {"name": "task_a", "instructions": "Do A"},
            {"name": "task_b", "instructions": "Do B"},
        ]
    )

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.task_finishes == []


async def test_zero_tool_call_task_still_gets_task_start_and_task_finish_pair():
    emitter = FakeEmitter()
    loop = ScriptedLoop([_result("no tools needed", tool_invocations=0)])
    runner = _runner(loop=loop)
    request = _request([{"name": "task_a", "instructions": "Do A"}])

    await runner.execute(request, emitter, is_cancelled=never_cancelled)

    assert emitter.task_starts == [("task_a", 0)]
    assert len(emitter.task_finishes) == 1
    name, order, result = emitter.task_finishes[0]
    assert (name, order) == ("task_a", 0)
    assert result.final_text == "no tools needed"


# ---------------------------------------------------------------------------
# format_context_preamble: selecting the context's outputs.
# The fence format is tested with the shared formatter.
# ---------------------------------------------------------------------------


def test_format_context_preamble_raises_on_unknown_name():
    with pytest.raises(AgentServiceError):
        format_context_preamble(["missing"], {})


def test_format_context_preamble_injects_only_named_outputs_in_context_order():
    preamble = format_context_preamble(
        ["task_c", "task_a"],
        {"task_a": "answer a", "task_b": "answer b", "task_c": "answer c"},
    )

    assert "Task 'task_b'" not in preamble
    assert preamble.index("Task 'task_c':\nanswer c") < preamble.index("Task 'task_a':\nanswer a")


def test_format_context_preamble_empty_context_returns_empty_string():
    assert format_context_preamble([], {"task_a": "answer a"}) == ""


# ---------------------------------------------------------------------------
# Tests: logging redaction
# ---------------------------------------------------------------------------


async def test_unexpected_crash_logs_the_exception_class_without_its_message():
    secret_marker = "LIST_CRASH_SECRET_77777"
    raw_error_text = f"resolver exploded on sk-live-{secret_marker}"
    emitter = FakeEmitter()
    runner = _runner(resolver=RaisingResolver(raw_error_text))
    request = _request([{"name": "task_a", "instructions": "Do A"}])

    with capture_logs_at("DEBUG") as logs:
        await runner.execute(request, emitter, is_cancelled=never_cancelled)

    crash_line = log_line_starting_with(logs, "list_of_tasks crashed")
    assert "correlation_id=test-corr" in crash_line
    assert "RuntimeError" in crash_line
    assert "<redacted" in crash_line
    assert secret_marker not in "".join(logs)
    assert str(emitter.errors[0]) == raw_error_text


async def test_task_failure_logs_the_exception_class_without_its_message():
    emitter = FakeEmitter()
    loop = ScriptedLoop(
        [
            _result(
                None,
                stop_reason="llm_error",
                failure=_llm_failure(),
            )
        ]
    )
    runner = _runner(loop=loop)
    request = _request([{"name": "task_a", "instructions": "Do A"}])

    with capture_logs_at("DEBUG") as logs:
        await runner.execute(request, emitter, is_cancelled=never_cancelled)

    failed_line = log_line_starting_with(logs, "list_of_tasks failed")
    assert "correlation_id=test-corr" in failed_line
    assert "LoopFailedError" in failed_line
    assert "<redacted" in failed_line

    task_names_line = log_line_starting_with(logs, "list_of_tasks correlation_id=")
    assert "task_a" in task_names_line

    assert str(emitter.errors[0]) == "task 'task_a' failed: llm_error"


# ---------------------------------------------------------------------------
# Tests: each task's prompt reaches the audit trail
# ---------------------------------------------------------------------------


ATTACHMENT_SECRET = "sk-kb-secret-1"
ATTACHMENT_CONTENT = (
    f"Refunds are accepted within 30 days.\nPortal login {ATTACHMENT_SECRET}, password=xyz"
)


class AttachmentResolver(FakeResolver):
    """Resolves the agent with one knowledge attachment that carries a secret the run opened."""

    async def resolve(self, agent, request, knowledge_sink=None, *, is_cancelled, register_secret):
        resolved = await super().resolve(
            agent, request, knowledge_sink, is_cancelled=is_cancelled, register_secret=register_secret
        )
        register_secret(ATTACHMENT_SECRET)
        attachment = ContextAttachment(role="system", content=ATTACHMENT_CONTENT, source="kb://doc-1")
        return ResolvedAgent(
            agent_id=resolved.agent_id,
            context=resolved.context,
            tools=resolved.tools,
            attachments=[attachment],
        )


ANSWER_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
}


async def test_each_task_publishes_its_full_prompt_before_the_first_reply():
    stream = RecordingStream()
    emitter = RedisStreamToolEventEmitter(stream, "agent.results", "test-corr", result_stream_ttl_s=60)
    llm = FakeLLMClient(
        [
            [
                LLMChunk(
                    tool_call_fragment=ToolCallFragment(
                        id="call_1", name=ANSWER_TOOL, arguments_delta='{"answer": "30 days"}'
                    )
                ),
                LLMChunk(finish_reason="tool_calls"),
            ],
            text_chunks("Dear customer, refunds take 30 days."),
        ]
    )
    deps = RunnerDependencies(
        resolver=AttachmentResolver(), loop=DefaultAgentLoop(llm, agent_cryptographer())
    )
    request = _request(
        [
            {"name": "policy", "instructions": "Find the refund window.", "output_schema": ANSWER_SCHEMA},
            {"name": "reply", "instructions": "Write the customer a reply."},
        ]
    )

    await ListOfTasksRunner(deps).execute(request, emitter, is_cancelled=never_cancelled)

    audit = [
        (fields["type"], json.loads(fields["payload"]))
        for fields in stream.published
        if fields["type"] in ("agent.llm_request", "agent.llm_reply")
    ]
    policy_events = [entry for entry in audit if entry[1]["task"] == {"name": "policy", "order": 0}]
    reply_events = [entry for entry in audit if entry[1]["task"] == {"name": "reply", "order": 1}]
    assert len(policy_events) + len(reply_events) == len(audit)

    for events, task_prompt_parts in (
        (policy_events, ["Find the refund window.", json.dumps(ANSWER_SCHEMA)]),
        (reply_events, ["Write the customer a reply."]),
    ):
        first_type, first_request = events[0]
        assert first_type == "agent.llm_request"
        assert "agent.llm_reply" in [event_type for event_type, _ in events]
        system, attachment, task_prompt = first_request["messages"][:3]
        assert system["role"] == "system"
        assert "Your name is researcher." in system["content"]
        assert "You research topics thoroughly." in system["content"]
        # The attachment is audited with its source, the opened secret and named credentials masked.
        assert (attachment["role"], attachment["content"]) == (
            "system",
            "[context source: kb://doc-1]\n"
            "Refunds are accepted within 30 days.\nPortal login [REDACTED], password=***",
        )
        assert task_prompt["role"] == "user"
        for part in task_prompt_parts:
            assert part in task_prompt["content"]

    # The model is still given the attachment as it is.
    assert llm.received_messages[0][1] == {
        "role": "system",
        "content": f"[context source: kb://doc-1]\n{ATTACHMENT_CONTENT}",
    }
