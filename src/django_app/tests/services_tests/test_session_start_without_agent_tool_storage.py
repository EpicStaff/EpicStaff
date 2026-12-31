"""A session starts without storage for its agents' tools when their account can't be issued.

Whether an agent's tool touches files is unknown at the start, so its account is
best-effort; a python node with file access needs its own. The storage server is the external
boundary, replaced by FakeStorageGateway; the failed write is a real database refusal.
"""

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.shared.models import GraphData, SessionData
from src.shared.models.graph_nodes import AgentNodeData, PythonNodeData
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from src.shared.models.tools import BaseToolData, PythonCodeData, PythonCodeToolData
from storage_credentials.exceptions import TemporaryCredentialIssueError
from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, Session
from tables.models.session_models import SessionWarningMessage
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec

from .test_run_code_storage_credentials import GATEWAY_PATH, ORG_CREDENTIALS_PATH, FakeStorageGateway

TAKEN_KEY = "key-taken-by-another-session"
NODE_ACCESS, AGENT_ACCESS = "node-access", "agent-access"


class AgentToolAccountGateway(FakeStorageGateway):
    """Mints the node's account, and refuses the agent tool's one or gives it a taken key."""

    def __init__(self, *, refuses: bool):
        super().__init__()
        self.refuses = refuses

    async def create_service_account(self, **kwargs):
        if "agent-file.txt" not in json.dumps(kwargs["policy"]):
            return "node-key", "node-secret"
        if self.refuses:
            raise ConnectionError("storage is down")
        return TAKEN_KEY, "agent-secret"


def _code(path: str, access_key: str) -> PythonCodeData:
    return PythonCodeData(
        code="def main(): return 1",
        entrypoint="main",
        use_storage=True,
        storage_allowed_paths=[path],
        storage_org_prefix="org_1",
        storage_access_key=access_key,
    )


def _reads(path: str) -> list[StorageAccessEntry]:
    return [
        StorageAccessEntry(
            path=path, allowed_actions={StorageAction.READ}, denied_actions=set()
        )
    ]


def _session_data(session: Session) -> SessionData:
    tool = PythonCodeToolData(
        id=1, name="tool", description="", python_code=_code("agent-file.txt", AGENT_ACCESS)
    )
    graph = GraphData(
        graph_id=session.graph_id,
        name="flow",
        entrypoint="__end__",
        end_node=None,
        python_node_list=[
            PythonNodeData(
                node_name="node",
                input_map={},
                python_code=_code("node-file.txt", NODE_ACCESS),
            )
        ],
        agent_node_list=[
            AgentNodeData(
                node_name="agent",
                input_map={},
                tools=[BaseToolData(unique_name="python-code-tool:1", data=tool)],
                storage_access_key=AGENT_ACCESS,
            )
        ],
    )
    return SessionData(
        id=session.id,
        org_id=session.graph.org_id,
        audit_retention_days=0,
        graph=graph,
        storage_access_by_key={
            NODE_ACCESS: _reads("node-file.txt"),
            AGENT_ACCESS: _reads("agent-file.txt"),
        },
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("refuses", "revoked"),
    [(True, []), (False, [TAKEN_KEY])],
    ids=["not-minted", "not-stored"],
)
def test_a_session_starts_without_storage_for_its_agent_tools(
    default_org, monkeypatch, django_capture_on_commit_callbacks, refuses, revoked
):
    graph = Graph.objects.create(name="flow", org=default_org)
    other_session = Session.objects.create(graph=graph, status=Session.SessionStatus.RUN)
    TemporaryStorageAccount.objects.create(session=other_session, access_key=TAKEN_KEY)
    gateway = AgentToolAccountGateway(refuses=refuses)
    session_manager = SessionManagerService()
    published = []
    monkeypatch.setattr(
        session_manager, "create_session_data", lambda session, **kwargs: _session_data(session)
    )
    monkeypatch.setattr(
        session_manager.redis_service,
        "publish_session_data",
        lambda **kwargs: published.append(kwargs) or 1,
    )

    with (
        patch(GATEWAY_PATH, gateway),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
        django_capture_on_commit_callbacks(execute=True),
    ):
        session_id = session_manager.run_session(
            graph_id=graph.id, variables={}, trigger=TriggerSpec.manual()
        )

    (message,) = published
    sent_graph = message["session_data"].graph
    tool_code = sent_graph.agent_node_list[0].tools[0].data.python_code
    assert (
        tool_code.use_storage,
        tool_code.storage_allowed_paths,
        tool_code.storage_org_prefix,
        tool_code.storage_access_key,
    ) == (False, None, None, None)
    node_code = sent_graph.python_node_list[0].python_code
    assert (
        node_code.use_storage,
        node_code.storage_allowed_paths,
        node_code.storage_access_key,
    ) == (True, ["node-file.txt"], NODE_ACCESS)
    assert {
        key: account.access_key
        for key, account in message["storage_credentials_by_access_key"].items()
    } == {NODE_ACCESS: "node-key"}
    assert list(
        TemporaryStorageAccount.objects.filter(session_id=session_id).values_list(
            "access_key", flat=True
        )
    ) == ["node-key"]
    assert gateway.deleted == revoked
    assert Session.objects.get(pk=session_id).status == Session.SessionStatus.PENDING
    (warning,) = SessionWarningMessage.objects.get(session_id=session_id).messages
    assert str(TemporaryCredentialIssueError()) in warning
