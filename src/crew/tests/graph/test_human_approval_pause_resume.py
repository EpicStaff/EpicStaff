"""A Human approval node pauses the session in crew and a resume continues it.

The real graph runs: Python nodes on the in-process executor, task nodes on a fake agent
service. Django is replaced at the HTTP boundary: the pause client posts to an
httpx.MockTransport that answers as the pause endpoint would. The session status and
graph messages go to a recording Redis service, remembered outputs to fake Redis.
"""

from __future__ import annotations

import asyncio
import json
from unittest.mock import AsyncMock, Mock

import httpx
import pytest
from fakeredis import FakeAsyncRedis
from prometheus_client import REGISTRY

from services.graph.events import StopEvent
from services.graph.graph_session_manager_service import GraphSessionManagerService
from src.shared.models import SessionData, TaskNodeData
from tests.graph.test_agent_and_task_nodes import AGENT, FakeAgentService
from tests.graph.test_graph_builder import FakePythonCodeExecutorService

pytestmark = pytest.mark.asyncio

SESSION_ID = 77
BASE_URL = "http://django:8000/api/"
HUMAN_NODE_ID = 31
PAUSE_PATH = f"/api/internal/sessions/{SESSION_ID}/pause/"
CHECKPOINT_FORMAT = "langgraph-jsonplus/1"
TOO_LARGE_REASON = "Session state is too large to pause."
CANNOT_RESUME_REASON = "The paused session can no longer be resumed."

DECISION_APPROVED = {
    "decision": "approved",
    "answer": True,
    "comment": "Looks fine",
    "decided_by": {"kind": "member", "user_id": 5},
    "decided_by_display": "Mia Member",
    "decided_at": "2026-12-11T09:00:00+00:00",
}
DECISION_REJECTED = {**DECISION_APPROVED, "decision": "rejected", "answer": False, "comment": None}

# What the node writes to its output variable: an approval and a rejection are both
# "answered"; only the key named like the node's form holds the answer.
OUTPUT_APPROVED = {
    "status": "answered",
    "type": "boolean",
    "boolean": True,
    "comment": "Looks fine",
    "decided_by": {"kind": "member", "user_id": 5},
    "decided_by_display": "Mia Member",
    "decided_at": "2026-12-11T09:00:00+00:00",
}
OUTPUT_REJECTED = {**OUTPUT_APPROVED, "boolean": False, "comment": None}


def _python_node(name: str, code: str, output: str, input_map: dict | None = None) -> dict:
    return {
        "node_name": name,
        "python_code": {"code": code, "entrypoint": "main", "global_kwargs": {}},
        "input_map": input_map or {},
        "output_variable_path": output,
    }


def _human_node(approved: str | None, rejected: str | None) -> dict:
    return {
        "id": HUMAN_NODE_ID,
        "node_name": "Refund approval",
        "input_map": {"order_id": "variables.order.id"},
        "output_variable_path": "variables.approval",
        "message": "Approve the refund of order {order_id}?",
        "timeout_enabled": False,
        "approved_next_node": approved,
        "rejected_next_node": rejected,
        "timeout_next_node": None,
    }


def _refund_flow(approved: str | None = "Pay out", rejected: str | None = "Tell the customer"):
    """Prepare -> Refund approval -> (Approved: Pay out | Rejected: Tell the customer)."""
    return {
        "name": "Refunds",
        "entrypoint": "Prepare",
        "end_node": None,
        "python_node_list": [
            _python_node(
                "Prepare",
                "def main(order_id): return order_id + 1",
                "variables.prepared",
                {"order_id": "variables.order.id"},
            ),
            _python_node(
                "Pay out",
                "def main(order_id): return order_id * 10",
                "variables.paid",
                {"order_id": "variables.order.id"},
            ),
            _python_node("Tell the customer", "def main(): return 'sorry'", "variables.told"),
        ],
        "edge_list": [
            {"start_key": "__start__", "end_key": "Prepare"},
            {"start_key": "Prepare", "end_key": "Refund approval"},
        ],
        "human_approval_node_list": [_human_node(approved, rejected)],
    }


def _task(name: str, remember_output: bool) -> dict:
    return TaskNodeData(
        node_name=name,
        agent_definition=AGENT,
        instructions=f"{name}.",
        remember_output=remember_output,
        input_map={},
        output_variable_path=f"variables.{name.lower()}",
    ).model_dump()


def _budget_flow():
    """Summarize (remembered) -> Refund approval -> Approved: Reply."""
    return {
        "name": "Refunds",
        "entrypoint": "Summarize",
        "end_node": None,
        "task_node_list": [_task("Summarize", True), _task("Reply", False)],
        "edge_list": [
            {"start_key": "__start__", "end_key": "Summarize"},
            {"start_key": "Summarize", "end_key": "Refund approval"},
        ],
        "human_approval_node_list": [_human_node("Reply", None)],
    }


def _session(graph: dict, resume: dict | None = None, token_budget: int | None = None):
    return SessionData.model_validate(
        {
            "id": SESSION_ID,
            "org_id": 1,
            "audit_retention_days": 0,
            "initial_state": {"order": {"id": 7}},
            "token_budget": token_budget,
            "graph": graph,
            "resume": resume,
        }
    )


class Django:
    """Answers the pause endpoint with `status_code` and records what crew posted."""

    def __init__(self, status_code: int = 201, error_code: str | None = None):
        self.status_code = status_code
        self.error_code = error_code
        self.pauses: list[dict] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == PAUSE_PATH
        self.pauses.append(json.loads(request.content))
        if self.error_code is None:
            return httpx.Response(self.status_code, json={})
        error = {"code": self.error_code, "detail": "", "attr": None, "context": None}
        return httpx.Response(
            self.status_code, json={"type": "client_error", "errors": [error]}
        )


@pytest.fixture(autouse=True)
def _reset_singleton():
    from utils.singleton_meta import SingletonMeta

    SingletonMeta._instances.pop(GraphSessionManagerService, None)
    yield
    SingletonMeta._instances.pop(GraphSessionManagerService, None)


@pytest.fixture
def redis_service():
    service = Mock()
    service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    service.aupdate_session_status = AsyncMock()
    service.aset_session_final_variables = AsyncMock()
    service.aadd_graph_message = AsyncMock()
    return service


@pytest.fixture
def agent():
    return FakeAgentService(
        result={"final_text": "Summary of the case", "token_usage": {"total_tokens": 300}}
    )


@pytest.fixture
def make_service(redis_service, agent):
    async def build(django: Django) -> GraphSessionManagerService:
        from clients.session_pause import SessionPauseClient

        pause_client = SessionPauseClient(
            BASE_URL, api_key="secret", timeout=5.0, transport=httpx.MockTransport(django.handle)
        )
        await pause_client.start()
        return GraphSessionManagerService(
            redis_service=redis_service,
            python_code_executor_service=FakePythonCodeExecutorService(),
            session_schema_channel="session_schema",
            session_timeout_channel="session_timeout",
            stop_session_channel="stop_session",
            knowledge_search_service=Mock(),
            secrets_cryptographer=Mock(),
            agent_task_service=agent,
            session_pause_client=pause_client,
            max_concurrent_sessions=1,
        )

    return build


async def _run(service: GraphSessionManagerService, session: SessionData) -> None:
    # A paused session returns at once: it must not hold its slot while it waits.
    async with asyncio.timeout(10):
        await service.session_runner(session, StopEvent())


def _messages(redis_service) -> list[dict]:
    return [json.loads(call.args[1]) for call in redis_service.aadd_graph_message.await_args_list]


def _types(messages: list[dict]) -> list[str]:
    return [message["message_data"]["message_type"] for message in messages]


def _statuses(redis_service) -> list[dict]:
    return [call.kwargs for call in redis_service.aupdate_session_status.await_args_list]


def _final_variables(redis_service) -> dict:
    return redis_service.aset_session_final_variables.await_args.kwargs["variables"]


async def _paused(make_service, redis_service, graph: dict, token_budget=None) -> dict:
    """Run `graph` up to the pause; return the body crew posted to Django."""
    django = Django()
    await _run(await make_service(django), _session(graph, token_budget=token_budget))
    (posted,) = django.pauses
    return posted


def _resume(posted: dict, decision: dict) -> dict:
    return {
        "checkpoint": posted["checkpoint"],
        "checkpoint_format": posted["checkpoint_format"],
        "envelope": posted["envelope"],
        "decision": decision,
    }


async def test_reaching_the_node_pauses_the_session_cleanly(make_service, redis_service):
    django = Django()

    await _run(await make_service(django), _session(_refund_flow()))

    (posted,) = django.pauses
    assert posted["node_id"] == HUMAN_NODE_ID
    assert posted["message"] == "Approve the refund of order 7?"
    assert posted["checkpoint_format"] == CHECKPOINT_FORMAT
    assert isinstance(posted["checkpoint"], str) and posted["checkpoint"]
    assert posted["envelope"] == {"remembered_outputs": []}
    messages = _types(_messages(redis_service))
    assert "approval_requested" in messages
    assert "error" not in messages
    assert "graph_end" not in messages
    # Django sets `wait_for_user` once it stored the pause; crew says nothing after `run`.
    assert [status["status"] for status in _statuses(redis_service)] == ["run"]
    redis_service.aset_session_final_variables.assert_not_awaited()


async def test_a_run_that_pauses_counts_as_finished_waiting_for_the_user(
    make_service, redis_service
):
    waiting = {"status": "wait_for_user"}
    finished_before = REGISTRY.get_sample_value("epicstaff_sessions_finished_total", waiting) or 0
    in_progress_before = REGISTRY.get_sample_value("epicstaff_sessions_in_progress") or 0

    await _paused(make_service, redis_service, _refund_flow())

    assert (
        REGISTRY.get_sample_value("epicstaff_sessions_finished_total", waiting)
        == finished_before + 1
    )
    assert REGISTRY.get_sample_value("epicstaff_sessions_in_progress") == in_progress_before


async def test_resume_continues_on_the_approved_route_with_the_same_state(
    make_service, redis_service
):
    posted = await _paused(make_service, redis_service, _refund_flow())
    before_pause = _messages(redis_service)
    redis_service.aadd_graph_message.reset_mock()
    redis_service.aupdate_session_status.reset_mock()

    await _run(
        await make_service(Django()),
        _session(_refund_flow(), resume=_resume(posted, DECISION_APPROVED)),
    )

    assert _statuses(redis_service)[-1]["status"] == "end"
    variables = _final_variables(redis_service)
    assert variables["prepared"] == 8
    assert variables["paid"] == 70
    assert "told" not in variables
    assert variables["approval"] == OUTPUT_APPROVED
    after_resume = _messages(redis_service)
    decided = [
        message["message_data"]
        for message in after_resume
        if message["message_data"]["message_type"] == "approval_decided"
    ]
    assert len(decided) == 1
    assert decided[0]["decision"] == "approved"
    assert decided[0]["decided_by_display"] == "Mia Member"
    assert decided[0]["comment"] == "Looks fine"
    human_starts = [
        message
        for message in after_resume
        if message["name"] == "Refund approval"
        and message["message_data"]["message_type"] == "start"
    ]
    assert human_starts == []
    last_before = max(message["execution_order"] for message in before_pause)
    (pay_out_start,) = [
        message
        for message in after_resume
        if message["name"] == "Pay out" and message["message_data"]["message_type"] == "start"
    ]
    assert pay_out_start["execution_order"] > last_before


@pytest.mark.parametrize(
    ("flow", "decision", "expected_output", "expected_variable"),
    [
        pytest.param(
            _refund_flow(), DECISION_REJECTED, OUTPUT_REJECTED, "told", id="rejected-runs-its-route"
        ),
        pytest.param(
            _refund_flow(approved=None),
            DECISION_APPROVED,
            OUTPUT_APPROVED,
            None,
            id="empty-route-ends-the-flow",
        ),
    ],
)
async def test_the_outcome_picks_the_route_and_an_empty_route_ends_the_session(
    make_service, redis_service, flow, decision, expected_output, expected_variable
):
    posted = await _paused(make_service, redis_service, flow)
    redis_service.aupdate_session_status.reset_mock()

    await _run(await make_service(Django()), _session(flow, resume=_resume(posted, decision)))

    assert _statuses(redis_service)[-1]["status"] == "end"
    variables = _final_variables(redis_service)
    assert "paid" not in variables
    # A rejection is `boolean` false, never an empty `choices` or `text`.
    assert variables["approval"] == expected_output
    if expected_variable is not None:
        assert expected_variable in variables


def _answered(answer, other_option_selected: bool | None = None) -> dict:
    """The decision Django sends when a member answers a Choices or Text form with `answer`."""
    return {
        **DECISION_APPROVED,
        "decision": "answered",
        "answer": answer,
        "other_option_selected": other_option_selected,
        "comment": None,
    }


def _answered_output(answer_keys: dict) -> dict:
    """The output of an answered Choices or Text form: `answer_keys` holds `type` and the answer."""
    return {
        "status": "answered",
        **answer_keys,
        "comment": None,
        "decided_by": {"kind": "member", "user_id": 5},
        "decided_by_display": "Mia Member",
        "decided_at": "2026-12-11T09:00:00+00:00",
    }


def _choices_flow(
    answered: str | None, allow_multiple: bool = True, allow_other: bool = False
) -> dict:
    """Prepare -> Refund approval (Choices) -> Answered: `answered`."""
    flow = _refund_flow()
    flow["human_approval_node_list"] = [
        {
            **_human_node(approved=None, rejected=None),
            "response_type": "choices",
            "choices": ["Refund in full", "Partial refund", "Store credit"],
            "allow_multiple_choices": allow_multiple,
            "allow_other_answer": allow_other,
            "answered_next_node": answered,
        }
    ]
    return flow


def _text_flow(answered: str | None) -> dict:
    flow = _choices_flow(answered)
    flow["human_approval_node_list"][0].update(
        {"response_type": "text", "choices": [], "allow_multiple_choices": False}
    )
    return flow


@pytest.mark.parametrize(
    ("flow", "decision", "expected_output", "expected_paid"),
    [
        # Without an Other option the output has no `other_option_selected` key.
        pytest.param(
            _choices_flow("Pay out"),
            _answered(["Refund in full", "Store credit"]),
            _answered_output(
                {"type": "choices", "choices": ["Refund in full", "Store credit"]}
            ),
            70,
            id="several-choices-run-the-answered-route",
        ),
        # One allowed answer is still a list, so flows read `choices` the same way.
        pytest.param(
            _choices_flow(None, allow_multiple=False),
            _answered(["Partial refund"]),
            _answered_output({"type": "choices", "choices": ["Partial refund"]}),
            None,
            id="one-choice-empty-answered-route-ends-the-flow",
        ),
        pytest.param(
            _choices_flow("Pay out", allow_other=True),
            _answered(["Ship a replacement"], other_option_selected=True),
            _answered_output(
                {
                    "type": "choices",
                    "choices": ["Ship a replacement"],
                    "other_option_selected": True,
                }
            ),
            70,
            id="other-answer-is-flagged-true",
        ),
        pytest.param(
            _choices_flow("Pay out", allow_other=True),
            _answered(["Store credit"], other_option_selected=False),
            _answered_output(
                {"type": "choices", "choices": ["Store credit"], "other_option_selected": False}
            ),
            70,
            id="listed-choice-on-a-node-with-other-is-flagged-false",
        ),
        pytest.param(
            _text_flow("Pay out"),
            _answered("Refund it today"),
            _answered_output({"type": "text", "text": "Refund it today"}),
            70,
            id="text-runs-the-answered-route",
        ),
    ],
)
async def test_an_answer_follows_the_answered_route_with_the_answer_in_the_output(
    make_service, redis_service, flow, decision, expected_output, expected_paid
):
    posted = await _paused(make_service, redis_service, flow)
    redis_service.aupdate_session_status.reset_mock()

    await _run(await make_service(Django()), _session(flow, resume=_resume(posted, decision)))

    assert _statuses(redis_service)[-1]["status"] == "end"
    variables = _final_variables(redis_service)
    assert variables["approval"] == expected_output
    assert variables.get("paid") == expected_paid
    assert "told" not in variables


# Resume builds the node from the live flow, which may be edited while the session waits;
# the Other flag must follow what the approver was offered, which the decision carries.
@pytest.mark.parametrize(
    ("paused_flow", "resumed_flow", "decision", "expected_output"),
    [
        pytest.param(
            _choices_flow("Pay out", allow_other=True),
            _choices_flow("Pay out", allow_other=False),
            _answered(["Ship a replacement"], other_option_selected=True),
            _answered_output(
                {
                    "type": "choices",
                    "choices": ["Ship a replacement"],
                    "other_option_selected": True,
                }
            ),
            id="other-turned-off-after-the-pause-keeps-the-flag",
        ),
        pytest.param(
            _choices_flow("Pay out", allow_other=False),
            _choices_flow("Pay out", allow_other=True),
            _answered(["Store credit"], other_option_selected=None),
            _answered_output({"type": "choices", "choices": ["Store credit"]}),
            id="other-turned-on-after-the-pause-adds-no-flag",
        ),
    ],
)
async def test_the_other_flag_follows_the_decision_when_the_node_changed_during_the_pause(
    make_service, redis_service, paused_flow, resumed_flow, decision, expected_output
):
    posted = await _paused(make_service, redis_service, paused_flow)
    redis_service.aupdate_session_status.reset_mock()

    await _run(
        await make_service(Django()), _session(resumed_flow, resume=_resume(posted, decision))
    )

    assert _statuses(redis_service)[-1]["status"] == "end"
    assert _final_variables(redis_service)["approval"] == expected_output


def _without_approvers(flow: dict) -> dict:
    """`flow` with its Human approval node marked as having no active approver."""
    (human_node,) = flow["human_approval_node_list"]
    return {**flow, "human_approval_node_list": [{**human_node, "has_approvers": False}]}


def _started_nodes(redis_service) -> list[str]:
    return [
        message["name"]
        for message in _messages(redis_service)
        if message["message_data"]["message_type"] == "start"
    ]


def _error_cards(redis_service) -> list[tuple[str, dict]]:
    return [
        (message["name"], message["message_data"]["error"])
        for message in _messages(redis_service)
        if message["message_data"]["message_type"] == "error"
    ]


@pytest.mark.parametrize(
    "flow",
    [
        pytest.param(_refund_flow(), id="boolean"),
        pytest.param(_choices_flow("Pay out"), id="choices"),
        pytest.param(_text_flow("Pay out"), id="text"),
    ],
)
async def test_a_node_without_approvers_fails_the_session_and_takes_no_route(
    make_service, redis_service, flow
):
    django = Django()

    await _run(await make_service(django), _session(_without_approvers(flow)))

    assert _statuses(redis_service)[-1]["status"] == "error"
    assert django.pauses == []
    assert "approval_requested" not in _types(_messages(redis_service))
    assert _started_nodes(redis_service) == ["Prepare", "Refund approval"]
    ((node_name, error),) = _error_cards(redis_service)
    assert node_name == "Refund approval"
    assert error["code"] == "node_not_configured"
    assert "has no active approvers" in error["detail"]


async def test_after_a_resume_the_next_node_without_approvers_fails_the_session(
    make_service, redis_service
):
    flow = _refund_flow(approved="Final approval")
    (first_node,) = flow["human_approval_node_list"]
    final_node = {**_human_node("Pay out", None), "id": 32, "node_name": "Final approval"}
    flow["human_approval_node_list"] = [first_node, final_node]
    posted = await _paused(make_service, redis_service, flow)
    redis_service.aadd_graph_message.reset_mock()
    redis_service.aupdate_session_status.reset_mock()
    flow["human_approval_node_list"] = [first_node, {**final_node, "has_approvers": False}]
    django = Django()

    await _run(
        await make_service(django), _session(flow, resume=_resume(posted, DECISION_APPROVED))
    )

    assert _statuses(redis_service)[-1]["status"] == "error"
    assert django.pauses == []
    # Only the first node was decided; the second one took no route.
    assert _types(_messages(redis_service)).count("approval_decided") == 1
    assert _started_nodes(redis_service) == ["Final approval"]
    ((node_name, error),) = _error_cards(redis_service)
    assert node_name == "Final approval"
    assert error["code"] == "node_not_configured"
    assert "has no active approvers" in error["detail"]


async def test_a_paused_node_whose_approvers_left_still_follows_the_decision(
    make_service, redis_service
):
    posted = await _paused(make_service, redis_service, _refund_flow())
    redis_service.aupdate_session_status.reset_mock()

    await _run(
        await make_service(Django()),
        _session(
            _without_approvers(_refund_flow()), resume=_resume(posted, DECISION_REJECTED)
        ),
    )

    assert _statuses(redis_service)[-1]["status"] == "end"
    variables = _final_variables(redis_service)
    assert variables["approval"] == OUTPUT_REJECTED
    assert variables["told"] == "sorry"
    assert "paid" not in variables


async def test_the_approval_request_message_carries_only_the_message(make_service, redis_service):
    # The deadline lives on the approval request in Django; crew knows nothing of it.
    await _run(await make_service(Django()), _session(_refund_flow()))

    (requested,) = [
        message["message_data"]
        for message in _messages(redis_service)
        if message["message_data"]["message_type"] == "approval_requested"
    ]
    assert requested == {
        "message": "Approve the refund of order 7?",
        "message_type": "approval_requested",
    }


DECISION_TIMEOUT = {
    "decision": "timeout",
    "answer": None,
    "comment": None,
    "decided_by": {"kind": "system", "user_id": None},
    "decided_by_display": "Timeout",
    "decided_at": "2026-12-11T10:00:00+00:00",
}


def _timeout_output(response_type: str) -> dict:
    return {
        "status": "timeout",
        "type": response_type,
        "comment": None,
        "decided_by": {"kind": "system", "user_id": None},
        "decided_by_display": "Timeout",
        "decided_at": "2026-12-11T10:00:00+00:00",
    }


def _timeout_flow(timeout: str | None, flow: dict | None = None) -> dict:
    """`flow` (Boolean refunds by default) with timeout on -> Timeout: `timeout`."""
    flow = flow or _refund_flow()
    (human_node,) = flow["human_approval_node_list"]
    flow["human_approval_node_list"] = [
        {**human_node, "timeout_enabled": True, "timeout_next_node": timeout}
    ]
    return flow


@pytest.mark.parametrize(
    ("flow", "expected_output", "expected_told"),
    [
        # A timeout on a Boolean form is not a rejection: there is no `boolean` key at all.
        pytest.param(
            _timeout_flow("Tell the customer"),
            _timeout_output("boolean"),
            "sorry",
            id="timeout-runs-its-route",
        ),
        pytest.param(
            _timeout_flow(None), _timeout_output("boolean"), None, id="empty-timeout-route-ends"
        ),
        pytest.param(
            _timeout_flow("Tell the customer", _choices_flow("Pay out", allow_other=True)),
            _timeout_output("choices"),
            "sorry",
            id="choices-with-other-has-no-value-and-no-flag",
        ),
        pytest.param(
            _timeout_flow("Tell the customer", _text_flow("Pay out")),
            _timeout_output("text"),
            "sorry",
            id="text-has-no-value",
        ),
    ],
)
async def test_a_timeout_follows_the_timeout_route(
    make_service, redis_service, flow, expected_output, expected_told
):
    posted = await _paused(make_service, redis_service, flow)
    redis_service.aupdate_session_status.reset_mock()

    await _run(
        await make_service(Django()), _session(flow, resume=_resume(posted, DECISION_TIMEOUT))
    )

    assert _statuses(redis_service)[-1]["status"] == "end"
    variables = _final_variables(redis_service)
    assert variables["approval"] == expected_output
    assert variables.get("told") == expected_told
    assert "paid" not in variables


async def test_remembered_outputs_and_the_budget_survive_the_pause(
    make_service, redis_service, agent
):
    posted = await _paused(make_service, redis_service, _budget_flow(), token_budget=500)
    # The wait can outlast the remembered outputs' Redis TTL; the envelope carries them.
    await redis_service.aioredis_client.flushall()
    redis_service.aupdate_session_status.reset_mock()
    agent.token_budget = None

    await _run(
        await make_service(Django()),
        _session(_budget_flow(), resume=_resume(posted, DECISION_APPROVED), token_budget=500),
    )

    assert "Summary of the case" in agent.dispatched.instructions
    # The spend ledger enforces the budget; the resumed run's agent calls must carry it.
    assert agent.token_budget == 500
    assert _statuses(redis_service)[-1]["status"] == "end"


def _renamed_human_node_flow() -> dict:
    flow = _refund_flow()
    flow["human_approval_node_list"][0]["node_name"] = "Refund approval (v2)"
    flow["edge_list"][1]["end_key"] = "Refund approval (v2)"
    return flow


def _deleted_human_node_flow() -> dict:
    flow = _refund_flow()
    flow["human_approval_node_list"] = []
    flow["edge_list"] = flow["edge_list"][:1]
    return flow


@pytest.mark.parametrize(
    "changed_flow",
    [
        pytest.param(_renamed_human_node_flow(), id="human-node-renamed"),
        pytest.param(_deleted_human_node_flow(), id="human-node-deleted"),
    ],
)
async def test_a_resume_on_a_flow_changed_while_the_session_ran_ends_it_as_error(
    make_service, redis_service, changed_flow
):
    # The flow was saved while the session ran (so no waiting-sessions guard), and the
    # session paused on the flow it started with.
    posted = await _paused(make_service, redis_service, _refund_flow())
    redis_service.aupdate_session_status.reset_mock()

    await _run(
        await make_service(Django()),
        _session(changed_flow, resume=_resume(posted, DECISION_APPROVED)),
    )

    statuses = _statuses(redis_service)
    assert statuses[-1]["status"] == "error"
    assert CANNOT_RESUME_REASON in json.dumps(statuses[-1])
    redis_service.aset_session_final_variables.assert_not_awaited()


@pytest.mark.parametrize(
    ("status_code", "error_code", "expected_statuses"),
    [
        pytest.param(409, "session_not_running", ["run"], id="stopped-meanwhile-is-dropped"),
        pytest.param(413, "checkpoint_too_large", ["run", "error"], id="too-large-errors"),
    ],
)
async def test_pause_answers_from_django(
    make_service, redis_service, status_code, error_code, expected_statuses
):
    django = Django(status_code=status_code, error_code=error_code)

    await _run(await make_service(django), _session(_refund_flow()))

    assert len(django.pauses) == 1
    statuses = _statuses(redis_service)
    assert [status["status"] for status in statuses] == expected_statuses
    if "error" in expected_statuses:
        assert TOO_LARGE_REASON in json.dumps(statuses[-1])
    assert "graph_end" not in _types(_messages(redis_service))
