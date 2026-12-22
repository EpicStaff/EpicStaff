"""A checkpoint paused by the LangGraph version crew pinned still resumes.

The fixture holds a session paused by LangGraph 1.2.11 and the body crew posted to Django
for it (see generate_human_approval_checkpoint.py next to it). A session can wait for
approval longer than one release, so a LangGraph upgrade must still resume it. Keep this
test for every fixture file, old ones included.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from fakeredis import FakeAsyncRedis

from services.graph.events import StopEvent
from services.graph.graph_session_manager_service import GraphSessionManagerService
from src.shared.models import SessionData
from tests.graph.test_graph_builder import FakePythonCodeExecutorService

pytestmark = pytest.mark.asyncio

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "human_approval_checkpoint_langgraph_1.2.11.json"

DECISION_APPROVED = {
    "decision": "approved",
    "answer": True,
    "comment": None,
    "decided_by": {"kind": "member", "user_id": 5},
    "decided_by_display": "Mia Member",
    "decided_at": "2026-12-11T09:00:00+00:00",
}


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


async def test_a_checkpoint_from_langgraph_1_2_11_resumes_on_the_approved_route(redis_service):
    fixture = json.loads(FIXTURE.read_text())
    pause_request = fixture["pause_request"]
    session = SessionData(
        **fixture["session"],
        resume={
            "checkpoint": pause_request["checkpoint"],
            "checkpoint_format": fixture["checkpoint_format"],
            "envelope": pause_request["envelope"],
            "decision": DECISION_APPROVED,
        },
    )
    service = GraphSessionManagerService(
        redis_service=redis_service,
        python_code_executor_service=FakePythonCodeExecutorService(),
        session_schema_channel="session_schema",
        session_timeout_channel="session_timeout",
        stop_session_channel="stop_session",
        knowledge_search_service=Mock(),
        secrets_cryptographer=Mock(),
        session_pause_client=Mock(),
    )

    async with asyncio.timeout(10):
        await service.session_runner(session, StopEvent())

    statuses = [call.kwargs["status"] for call in redis_service.aupdate_session_status.await_args_list]
    assert statuses[-1] == "end"
    variables = redis_service.aset_session_final_variables.await_args.kwargs["variables"]
    assert variables["prepared"] == 8
    assert variables["paid"] == 70
    assert "told" not in variables
    assert variables["approval"]["status"] == "answered"
    assert variables["approval"]["boolean"] is True
