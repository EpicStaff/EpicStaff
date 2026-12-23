"""session_credential_service mints temporary storage accounts and records them.

The storage server (MinIO) is the external boundary, so `StorageAdminGateway` is the
one thing replaced; the policy it is handed is the real one the service built.
"""

from datetime import timedelta
from unittest import mock

import pytest
from django.conf import settings

from rbac.models import Organization
from src.shared.models.graph_nodes import EndNodeData, GraphData, PythonNodeData
from src.shared.models.sessions import SessionData
from src.shared.models.storage_scope import StorageAction, StorageGrant
from src.shared.models.tools import PythonCodeData
from storage_credentials.exceptions import (
    CredentialScopeValidationError,
    OrgStorageCredentialMissingError,
    TemporaryCredentialIssueError,
)
from realtime.models import RealtimeAgentChat
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services.org_credential_store import org_credential_store
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import Graph, PythonCodeResult, Secret, Session

GATEWAY = "storage_credentials.services.session_credential_service.StorageAdminGateway"
BUCKET = settings.STORAGE_BUCKET_NAME


@pytest.fixture
def org(db):
    org = Organization.objects.create(name="Minting Org")
    org_credential_store.save(org=org, access_key="org_access_key", secret_key="org_secret_key")
    return org


@pytest.fixture
def session(org):
    return Session.objects.create(
        graph=Graph.objects.create(org=org, name="Test Graph"), status=Session.SessionStatus.PENDING
    )


@pytest.fixture
def python_code_result(org):
    return PythonCodeResult.objects.create(execution_id="exec-scope", org=org)


@pytest.fixture
def gateway():
    """Each gateway the service builds mints the next key: key_1, key_2, ..."""
    minted = iter(range(1, 100))
    instances: list[mock.AsyncMock] = []

    def build(**_):
        instance = mock.AsyncMock()
        number = next(minted)
        instance.create_service_account.return_value = (f"key_{number}", f"secret_{number}")
        instances.append(instance)
        return instance

    with mock.patch(GATEWAY, side_effect=build):
        yield instances


def _storage_node(
    name: str, paths: list[str], org_prefix: str = "org_123", grant: StorageGrant | None = None
) -> PythonNodeData:
    return PythonNodeData(
        node_name=name,
        python_code=PythonCodeData(
            venv_name="test",
            code="x = 1",
            entrypoint="main",
            libraries=[],
            use_storage=True,
            storage_allowed_paths=paths,
            storage_org_prefix=org_prefix,
            storage_grant=grant,
        ),
        input_map={},
    )


def _granted_node() -> PythonNodeData:
    """A node with its own storage grant: the session does not start without its account."""
    return _storage_node("node", ["test_path/"], grant=StorageGrant(read=True))


def _session_data(session_id: int, nodes: list[PythonNodeData]) -> SessionData:
    graph = GraphData(
        graph_id=1,
        name="test_graph",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=nodes,
    )
    return SessionData(id=session_id, org_id=1, audit_retention_days=0, graph=graph, unique_subgraph_list=[])


def _minted_call(gateway_instance: mock.AsyncMock) -> dict:
    gateway_instance.create_service_account.assert_awaited_once()
    return gateway_instance.create_service_account.await_args.kwargs


def _object_resources(policy: dict) -> list[str]:
    return [
        resource
        for statement in policy["Statement"]
        if statement["Effect"] == "Allow" and "s3:GetObject" in statement["Action"]
        for resource in statement["Resource"]
    ]


def test_a_session_without_storage_using_nodes_gets_no_account(session, gateway, org):
    result = session_credential_service.issue_for_session(
        session_data=_session_data(session.id, []), session_orm=session, org=org
    )

    assert result is None
    assert gateway == []
    assert not TemporaryStorageAccount.objects.exists()


def test_repeated_issues_in_one_process_each_mint_and_record_an_account(session, gateway, org):
    """asyncio.run runs for real twice: a client cached across calls used to fail the
    second one with "Event loop is closed"."""
    second_session = Session.objects.create(graph=session.graph, status=Session.SessionStatus.PENDING)

    first = session_credential_service.issue_for_session(
        session_data=_session_data(session.id, [_storage_node("node", ["test_path/"])]),
        session_orm=session,
        org=org,
    )
    second = session_credential_service.issue_for_session(
        session_data=_session_data(second_session.id, [_storage_node("node", ["test_path/"])]),
        session_orm=second_session,
        org=org,
    )

    assert (first.access_key, first.secret_key) == ("key_1", "secret_1")
    assert (second.access_key, second.secret_key) == ("key_2", "secret_2")
    assert set(TemporaryStorageAccount.objects.values_list("session_id", "access_key")) == {
        (session.id, "key_1"),
        (second_session.id, "key_2"),
    }


def test_a_session_policy_covers_every_nodes_paths_under_the_minting_orgs_prefix(session, gateway, org):
    """A node claiming another org's prefix must not widen the account beyond the
    minting org's own prefix."""
    nodes = [
        _storage_node("node_a", ["path_a/"], org_prefix="org_999"),
        _storage_node("node_b", ["path_b/"]),
    ]

    session_credential_service.issue_for_session(
        session_data=_session_data(session.id, nodes), session_orm=session, org=org
    )

    (minting_gateway,) = gateway
    assert _object_resources(_minted_call(minting_gateway)["policy"]) == [
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/path_a/*",
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/path_b/*",
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/sessions/{session.id}/*",
    ]


def test_a_failed_db_write_is_reported_without_the_db_error_or_the_key(session, gateway, org):
    """DRF renders `detail` verbatim, and an IntegrityError can embed the access key."""
    with mock.patch(
        "storage_credentials.models.TemporaryStorageAccount.objects.bulk_create",
        side_effect=Exception("DB write failed: Key (access_key)=(key_1) already exists"),
    ):
        with pytest.raises(TemporaryCredentialIssueError) as exc_info:
            session_credential_service.issue_for_session(
                session_data=_session_data(session.id, [_granted_node()]),
                session_orm=session,
                org=org,
            )

    detail = str(exc_info.value)
    assert "DB write failed" not in detail
    assert "key_1" not in detail


def test_a_test_run_account_is_scoped_under_the_minting_orgs_prefix_and_recorded(
    python_code_result, gateway, org
):
    credentials = session_credential_service.issue_for_test_run(
        python_code_result=python_code_result,
        storage_allowed_paths=["test-runs/exec-scope/"],
        org_id=org.id,
        own_paths=["test-runs/exec-scope/"],
        shared_actions=frozenset(StorageAction),
    )

    assert credentials.access_key == "key_1"
    (minting_gateway,) = gateway
    assert _object_resources(_minted_call(minting_gateway)["policy"]) == [
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/test-runs/exec-scope/*"
    ]
    assert TemporaryStorageAccount.objects.filter(
        python_code_result=python_code_result, access_key="key_1"
    ).exists()


def test_a_realtime_chat_account_is_scoped_under_the_minting_orgs_prefix_and_recorded(gateway, org):
    chat = RealtimeAgentChat.objects.create(connection_key="conn-org-prefix")

    credentials = session_credential_service.issue_for_realtime_chat(
        realtime_agent_chat=chat,
        storage_allowed_paths=["shared/notes.txt"],
        org_id=org.id,
    )

    assert credentials.access_key == "key_1"
    (minting_gateway,) = gateway
    assert _object_resources(_minted_call(minting_gateway)["policy"]) == [
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/shared/notes.txt"
    ]
    assert TemporaryStorageAccount.objects.filter(realtime_agent_chat=chat, access_key="key_1").exists()


def test_a_minted_account_expires_after_the_configured_ttl(python_code_result, gateway, org, settings):
    """The backend expires the account itself, so a key whose revoke failed still ends."""
    settings.STORAGE_TEMP_CREDENTIALS_TTL_HOURS = 6

    session_credential_service.issue_for_test_run(
        python_code_result=python_code_result,
        storage_allowed_paths=["test-runs/exec-scope/"],
        org_id=org.id,
        own_paths=[],
        shared_actions=frozenset(StorageAction),
    )

    (minting_gateway,) = gateway
    assert _minted_call(minting_gateway)["expiration"] == timedelta(hours=6)


@pytest.mark.parametrize(
    "paths",
    [["../org_999/secrets/"], [], ["   "]],
    ids=["traversal", "no-paths", "blank-path"],
)
def test_a_bad_scope_is_refused_before_storage_is_contacted(python_code_result, gateway, org, paths):
    with pytest.raises(CredentialScopeValidationError):
        session_credential_service.issue_for_test_run(
            python_code_result=python_code_result,
            storage_allowed_paths=paths,
            org_id=org.id,
            own_paths=[],
            shared_actions=frozenset(StorageAction),
        )

    assert gateway == []
    assert not TemporaryStorageAccount.objects.exists()


@pytest.mark.parametrize(
    ("allowed_paths", "own_paths", "expected_folder"),
    [
        ([], ["sessions/9/"], "sessions/9/*"),
        # A leading "/" must not produce a bucket-root resource.
        (["/escaped/"], [], "escaped/*"),
    ],
    ids=["own-folder-only", "absolute-path"],
)
def test_a_test_run_is_granted_only_folders_under_its_org(
    python_code_result, gateway, org, allowed_paths, own_paths, expected_folder
):
    session_credential_service.issue_for_test_run(
        python_code_result=python_code_result,
        storage_allowed_paths=allowed_paths,
        org_id=org.id,
        own_paths=own_paths,
        shared_actions=frozenset(StorageAction),
    )

    (minting_gateway,) = gateway
    assert _object_resources(_minted_call(minting_gateway)["policy"]) == [
        f"arn:aws:s3:::{BUCKET}/org_{org.id}/{expected_folder}"
    ]


def test_an_org_without_its_storage_credential_gets_the_missing_credential_error(session, gateway, org):
    org_credential_store.delete(org_id=org.id)

    with pytest.raises(OrgStorageCredentialMissingError):
        session_credential_service.issue_for_session(
            session_data=_session_data(session.id, [_granted_node()]),
            session_orm=session,
            org=org,
        )

    assert gateway == []
    assert not TemporaryStorageAccount.objects.exists()


def test_an_unreadable_storage_credential_is_a_temporary_issue(session, gateway, org):
    Secret.all_objects.filter(org=org, system=True).update(value="not-an-encrypted-value")

    with pytest.raises(TemporaryCredentialIssueError):
        session_credential_service.issue_for_session(
            session_data=_session_data(session.id, [_granted_node()]),
            session_orm=session,
            org=org,
        )

    assert gateway == []
