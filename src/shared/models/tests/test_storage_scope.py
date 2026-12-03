"""Rules carried by the storage-scoped models; plain fields and defaults are not retested."""

import pytest
from shared.models.graph_nodes import GraphData, PythonNodeData
from shared.models.sessions import SessionData
from shared.models.storage_scope import (
    StorageAccessEntry,
    StorageAction,
    StorageCredentials,
)
from shared.models.tools import PythonCodeData
from shared.models.tools import CodeTaskData

CODE_TASK = {
    "code": "print('hello')",
    "execution_id": "exec-123",
    "entrypoint": "main",
}


@pytest.mark.parametrize(
    ("credentials", "credentials_shown"),
    [(StorageCredentials(access_key="secret-access-key", secret_key="secret-key-value"), "present"), (None, "none")],
)
def test_log_summary_names_what_a_task_carries_but_never_a_secret(credentials, credentials_shown):
    task = CodeTaskData(
        **CODE_TASK,
        storage_credentials=credentials,
        secrets={"DBPASS": "very-secret-password"},
        execution_timeout=42,
        venv_id=7,
    )

    summary = task.log_summary()

    assert "secret-key-value" not in summary
    assert "very-secret-password" not in summary
    for shown in (
        "exec-123",
        "venv_id=7",
        "main",
        "execution_timeout=42",
        "secrets=1",
        f"storage_credentials={credentials_shown}",
    ):
        assert shown in summary


@pytest.mark.parametrize(
    "scope",
    [{}, {"org_id": 5}, {"storage_org_prefix": "org_42"}],
    ids=["neither", "no-prefix", "no-org"],
)
def test_a_storage_task_must_name_its_org_and_prefix(scope):
    with pytest.raises(ValueError, match="org_id and storage_org_prefix"):
        CodeTaskData(**CODE_TASK, use_storage=True, storage_allowed_paths=["/data"], **scope)


def test_a_complete_storage_scope_is_accepted():
    task = CodeTaskData(
        **CODE_TASK,
        use_storage=True,
        storage_allowed_paths=["/data"],
        storage_org_prefix="org_42",
        org_id=5,
        storage_credentials=StorageCredentials(access_key="access", secret_key="secret"),
    )

    assert task.use_storage is True


def test_access_key_and_its_entries_round_trip_through_json_inside_the_session_payload():
    entry = StorageAccessEntry(
        path="reports/",
        allowed_actions={StorageAction.READ},
        denied_actions={StorageAction.DELETE},
    )
    session = SessionData(
        id=1,
        org_id=1,
        audit_retention_days=0,
        graph=GraphData(
            name="g",
            python_node_list=[
                PythonNodeData(
                    node_name="n",
                    python_code=PythonCodeData(code="x", entrypoint="main", storage_access_key="k1"),
                    input_map={},
                )
            ],
            entrypoint="n",
            end_node=None,
        ),
        storage_access_by_key={"k1": [entry]},
        storage_credentials_by_access_key={"k1": StorageCredentials(access_key="ak", secret_key="sk")},
    )

    restored = SessionData.model_validate_json(session.model_dump_json())

    assert restored.graph.python_node_list[0].python_code.storage_access_key == "k1"
    assert restored.storage_access_by_key == {"k1": [entry]}
    assert restored.storage_credentials_by_access_key["k1"].access_key == "ak"


def test_a_payload_without_file_access_is_still_valid():
    old_payload = {
        "id": 1,
        "org_id": 1,
        "audit_retention_days": 0,
        "graph": {
            "name": "g",
            "python_node_list": [
                {
                    "node_name": "n",
                    "python_code": {"code": "x", "entrypoint": "main"},
                    "input_map": {},
                }
            ],
            "agent_node_list": [{"node_name": "agent"}],
            "task_node_list": [{"node_name": "task"}],
            "entrypoint": "n",
            "end_node": None,
        },
    }

    session = SessionData.model_validate(old_payload)

    assert session.storage_access_by_key == {}
    assert session.storage_credentials_by_access_key == {}
    assert session.graph.python_node_list[0].python_code.storage_access_key is None
    assert session.graph.agent_node_list[0].storage_access_key is None
