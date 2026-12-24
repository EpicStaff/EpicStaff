"""Generate the Human approval checkpoint fixture with the LangGraph version crew pins.

Runs the real crew pause path (session manager, graph builder, Human approval node and
checkpoint export) on the flow below and writes what crew would POST to Django's pause
route, next to the session it paused, to
`human_approval_checkpoint_langgraph_<version>.json` in this directory.

Run from the repository root, after `make uv-sync svc=crew`:

    PYTHONPATH=$PWD:$PWD/src:$PWD/src/crew \
        src/crew/.venv/bin/python src/crew/tests/graph/fixtures/generate_human_approval_checkpoint.py

Regenerate only when the pinned LangGraph changes; keep the old file, because a checkpoint
paused before an upgrade must still resume after it.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, Mock

from clients.session_pause import PauseOutcome
from fakeredis import FakeAsyncRedis
from services.graph.checkpoint_transfer import LANGGRAPH_VERSION
from services.graph.events import StopEvent
from services.graph.graph_session_manager_service import GraphSessionManagerService
from src.shared.models import PauseRequest, SessionData
from tests.graph.test_graph_builder import FakePythonCodeExecutorService

FIXTURE_DIRECTORY = Path(__file__).resolve().parent

HUMAN_NODE_ID = 31


def _python_node(name: str, code: str, output: str, input_map: dict) -> dict:
    return {
        "node_name": name,
        "python_code": {"code": code, "entrypoint": "main", "global_kwargs": {}},
        "input_map": input_map,
        "output_variable_path": output,
    }


# Prepare -> Refund approval -> (Approved: Pay out | Rejected: Tell the customer).
SESSION = {
    "id": 77,
    "org_id": 1,
    "audit_retention_days": 0,
    "initial_state": {"order": {"id": 7}},
    "graph": {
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
            _python_node("Tell the customer", "def main(): return 'sorry'", "variables.told", {}),
        ],
        "edge_list": [
            {"start_key": "__start__", "end_key": "Prepare"},
            {"start_key": "Prepare", "end_key": "Refund approval"},
        ],
        "human_approval_node_list": [
            {
                "id": HUMAN_NODE_ID,
                "node_name": "Refund approval",
                "input_map": {"order_id": "variables.order.id"},
                "output_variable_path": "variables.approval",
                "message": "Approve the refund of order {order_id}?",
                "timeout_enabled": False,
                "approved_next_node": "Pay out",
                "rejected_next_node": "Tell the customer",
                "timeout_next_node": None,
            }
        ],
    },
}


class RecordingPauseClient:
    """Stands in for SessionPauseClient: keeps what crew would POST and answers as stored."""

    def __init__(self):
        self.pause_requests: list[PauseRequest] = []

    async def pause(self, session_id: int, pause_request: PauseRequest) -> PauseOutcome:
        self.pause_requests.append(pause_request)
        return PauseOutcome.STORED


async def generate() -> Path:
    redis_service = Mock()
    redis_service.aioredis_client = FakeAsyncRedis(decode_responses=True)
    redis_service.aupdate_session_status = AsyncMock()
    redis_service.aset_session_final_variables = AsyncMock()
    redis_service.aadd_graph_message = AsyncMock()
    pause_client = RecordingPauseClient()
    service = GraphSessionManagerService(
        redis_service=redis_service,
        python_code_executor_service=FakePythonCodeExecutorService(),
        session_schema_channel="session_schema",
        session_timeout_channel="session_timeout",
        stop_session_channel="stop_session",
        knowledge_search_service=Mock(),
        secrets_cryptographer=Mock(),
        session_pause_client=pause_client,
    )

    await service.session_runner(SessionData.model_validate(SESSION), StopEvent())

    (pause_request,) = pause_client.pause_requests
    path = FIXTURE_DIRECTORY / f"human_approval_checkpoint_langgraph_{LANGGRAPH_VERSION}.json"
    fixture = {
        "langgraph_version": LANGGRAPH_VERSION,
        "checkpoint_format": pause_request.checkpoint_format,
        "session": SESSION,
        "pause_request": pause_request.model_dump(mode="json"),
    }
    path.write_text(json.dumps(fixture, indent=2) + "\n")
    return path


if __name__ == "__main__":
    print(asyncio.run(generate()))
