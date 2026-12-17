"""AgentStreamEventForwarder: turns agent-service envelopes into session stream messages."""

import asyncio

import pytest

from services.graph.nodes.agent_stream_events import AgentStreamEventForwarder
from src.crew.services.graph import session_audit_provider
from src.crew.services.graph.session_audit_provider import (
    SessionAuditContext,
    clear_session_audit_context,
    register_session_audit_context,
)
from src.shared.audit.writers.session_writer import SessionAuditWriter
from src.shared.redis_streams import StreamEnvelope
from tests.graph.recording_audit_client import RecordingAuditClient


class RecordingMessageWriter:
    def __init__(self):
        self.messages: list[dict] = []

    def add_custom_message(self, session_id, node_name, writer, execution_order, message_data):
        self.messages.append(message_data)


@pytest.fixture
def message_writer():
    return RecordingMessageWriter()


@pytest.fixture
def forwarder(message_writer):
    return AgentStreamEventForwarder(
        custom_session_message_writer=message_writer,
        session_id=1,
        node_name="agent_node_1",
        writer=lambda message: None,
        execution_order=1,
        stream_message_type="agent_node_stream",
        agent_id=7,
    )


def test_fallback_envelope_becomes_an_llm_fallback_event_with_the_payload_unchanged(
    forwarder, message_writer
):
    payload = {
        "task": {"name": "task_a", "order": 0},
        "primary": {"config_name": "main", "model": "gpt-4o"},
        "fallback": {"config_name": None, "model": "claude-sonnet"},
        "error_type": "RateLimitError",
    }

    forwarder(StreamEnvelope(type="agent.llm_fallback", correlation_id="corr-1", payload=payload))

    assert message_writer.messages == [
        {
            "message_type": "agent_node_stream",
            "event": "llm_fallback",
            "step_id": 1,
            "is_final": False,
            "agent_id": 7,
            "data": payload,
        }
    ]


def test_tool_and_knowledge_search_durations_reach_the_session(forwarder, message_writer):
    forwarder(
        StreamEnvelope(
            type="agent.tool_result",
            correlation_id="corr-1",
            payload={"tool_call_id": "call_1", "is_error": False, "duration_ms": 1250},
        )
    )
    forwarder(
        StreamEnvelope(
            type="agent.knowledge_search",
            correlation_id="corr-1",
            payload={"knowledge_query": "refund policy", "duration_ms": 250},
        )
    )

    tool_result, extracted_chunks = message_writer.messages
    assert (tool_result["event"], tool_result["data"]["duration_ms"]) == ("tool_result", 1250)
    assert (extracted_chunks["message_type"], extracted_chunks["duration_ms"]) == ("extracted_chunks", 250)


def test_fallback_skipped_notice_is_one_message_that_takes_a_step_number(forwarder, message_writer):
    forwarder.forward_fallback_skipped("Fallback LLM was skipped: no API key.")
    forwarder(StreamEnvelope(type="agent.task_start", correlation_id="corr-1", payload={}))

    assert [(message["event"], message["step_id"]) for message in message_writer.messages] == [
        ("llm_fallback_skipped", 1),
        ("task_start", 2),
    ]
    assert message_writer.messages[0] == {
        "message_type": "agent_node_stream",
        "event": "llm_fallback_skipped",
        "step_id": 1,
        "is_final": False,
        "agent_id": 7,
        "data": {"message": "Fallback LLM was skipped: no API key."},
    }


# The prompts sent to the model and its replies go to the session audit trail only:
# the session page never shows them, and they take no step number.

AUDIT_SESSION_ID = 1


@pytest.fixture
def audit_client(monkeypatch):
    client = RecordingAuditClient()
    writer = SessionAuditWriter(client)
    monkeypatch.setattr(session_audit_provider, "SESSION_AUDIT_TRAIL_ENABLED", True)
    monkeypatch.setattr(session_audit_provider, "get_session_audit_writer", lambda: writer)
    register_session_audit_context(
        AUDIT_SESSION_ID, SessionAuditContext(org_id=3, flow_name="flow", audit_retention_days=0)
    )
    yield client
    clear_session_audit_context(AUDIT_SESSION_ID)


async def _let_audit_tasks_run() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


LLM_REQUEST = {
    "task": {"name": "task_a", "order": 0},
    "llm_call": 1,
    "messages": [
        {"role": "system", "content": "Your name is Researcher.", "truncated": False},
        {"role": "user", "content": "Find the refund window.", "truncated": False},
    ],
}
LLM_REPLY = {
    "task": {"name": "task_a", "order": 0},
    "llm_call": 1,
    "message": {"role": "assistant", "content": "30 days.", "truncated": False},
}


@pytest.mark.asyncio
async def test_prompts_and_replies_reach_only_the_audit_and_take_no_step(
    forwarder, message_writer, audit_client
):
    forwarder(StreamEnvelope(type="agent.llm_request", correlation_id="corr-1", payload=LLM_REQUEST))
    forwarder(StreamEnvelope(type="agent.llm_reply", correlation_id="corr-1", payload=LLM_REPLY))
    forwarder(StreamEnvelope(type="agent.tool_call", correlation_id="corr-1", payload={"id": "call_1"}))
    await _let_audit_tasks_run()

    assert [(event.name, event.kind, event.details) for event in audit_client.events] == [
        (
            "agent_node_1",
            "event",
            {"message_type": "agent_node_stream", "event": "llm_request", "agent_id": 7, "data": LLM_REQUEST},
        ),
        (
            "agent_node_1",
            "event",
            {"message_type": "agent_node_stream", "event": "llm_reply", "agent_id": 7, "data": LLM_REPLY},
        ),
    ]
    assert [(message["event"], message["step_id"]) for message in message_writer.messages] == [
        ("tool_call", 1)
    ]


@pytest.mark.asyncio
async def test_a_failed_audit_write_neither_escapes_nor_stops_the_next_one(
    monkeypatch, forwarder, audit_client
):
    working_writer = session_audit_provider.get_session_audit_writer()
    calls = {"count": 0}

    def writer_failing_once():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("auditor client broke")
        return working_writer

    monkeypatch.setattr(session_audit_provider, "get_session_audit_writer", writer_failing_once)

    forwarder(StreamEnvelope(type="agent.llm_request", correlation_id="corr-1", payload=LLM_REQUEST))
    forwarder(StreamEnvelope(type="agent.llm_reply", correlation_id="corr-1", payload=LLM_REPLY))
    await _let_audit_tasks_run()

    assert [event.details["event"] for event in audit_client.events] == ["llm_reply"]
