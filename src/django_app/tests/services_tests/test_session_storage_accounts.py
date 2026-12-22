"""A session's temporary storage accounts: one per file access key, minted and revoked together.

Exercised through the real services and database; only the storage backend's admin API
is replaced (FakeStorageGateway). The policy is what enforces the file access, so it is
what is asserted.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from src.shared.models.graph_nodes import EndNodeData, GraphData, PythonNodeData
from src.shared.models.sessions import SessionData
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction
from src.shared.models.tools import PythonCodeData
from storage_credentials.exceptions import TemporaryCredentialIssueError
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import Graph, Session

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

from .test_run_code_storage_credentials import GATEWAY_PATH, ORG_CREDENTIALS_PATH, FakeStorageGateway

GET, PUT, DELETE = "s3:GetObject", "s3:PutObject", "s3:DeleteObject"


@pytest.fixture(autouse=True)
def _bucket(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"


@pytest.fixture
def gateway():
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
    ):
        yield fake


@pytest.fixture
def session(acme):
    graph = Graph.objects.create(org=acme, name="flow")
    return Session.objects.create(graph=graph, status=Session.SessionStatus.PENDING)


def _entries(*actions: StorageAction) -> list[StorageAccessEntry]:
    return [StorageAccessEntry(path="reports/", allowed_actions=set(actions), denied_actions=set())]


def _issue(session, org, access_by_key: dict[str, list[StorageAccessEntry]]):
    """Issue the accounts of a session with one storage-using python node per key; return them by key."""
    graph_data = GraphData(
        graph_id=1,
        name="g",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=[
            PythonNodeData(
                node_name=f"node {key}",
                python_code=PythonCodeData(
                    code="x = 1", entrypoint="main", use_storage=True, storage_access_key=key
                ),
                input_map={},
            )
            for key in access_by_key
        ],
    )
    return session_credential_service.issue_session_accounts(
        session_data=SessionData(
            id=session.pk,
            org_id=org.id,
            audit_retention_days=0,
            graph=graph_data,
            storage_access_by_key=access_by_key,
        ),
        session_orm=session,
        org=org,
    ).by_access_key


def _policy_of(gateway, credentials) -> dict:
    index = int(credentials.access_key.rsplit("-", 1)[1]) - 1
    return gateway.created[index]["policy"]


def _actions_on(policy: dict, path_suffix: str) -> list[str] | None:
    for statement in policy["Statement"]:
        if statement["Effect"] != "Allow" or "Condition" in statement:
            continue
        if any(resource.endswith(path_suffix) for resource in statement["Resource"]):
            return statement["Action"]
    return None


@pytest.mark.django_db
def test_each_key_gets_one_account_with_exactly_its_entries_and_every_action_in_the_own_folder(
    gateway, acme, session
):
    accounts = _issue(
        session,
        acme,
        {"read-only": _entries(StorageAction.READ), "read-delete": _entries(StorageAction.READ, StorageAction.DELETE)},
    )

    assert len(gateway.created) == 2
    assert TemporaryStorageAccount.objects.filter(session=session).count() == 2
    for key, expected in (("read-only", [GET]), ("read-delete", [GET, DELETE])):
        policy = _policy_of(gateway, accounts[key])
        assert _actions_on(policy, "/reports/*") == expected
        assert _actions_on(policy, f"/sessions/{session.pk}/*") == [GET, PUT, DELETE]
    assert accounts["read-delete"].shared_actions == [StorageAction.READ, StorageAction.DELETE]


@pytest.mark.django_db
def test_every_account_of_a_session_is_revoked_when_it_ends(gateway, acme, session):
    accounts = _issue(session, acme, {"a": _entries(StorageAction.READ), "b": _entries(StorageAction.WRITE)})

    session_credential_service.revoke_for_session(session.pk)

    assert set(gateway.deleted) == {credentials.access_key for credentials in accounts.values()}
    assert len(gateway.deleted) == 2
    assert not TemporaryStorageAccount.objects.filter(session=session).exists()


@pytest.mark.django_db
def test_a_failed_mint_among_several_revokes_the_ones_that_succeeded(gateway, acme, session):
    original = gateway.create_service_account

    async def second_mint_fails(**kwargs):
        if len(gateway.created) == 1:
            raise RuntimeError("backend down")
        return await original(**kwargs)

    gateway.create_service_account = second_mint_fails

    with pytest.raises(TemporaryCredentialIssueError):
        _issue(session, acme, {"a": _entries(StorageAction.READ), "b": _entries(StorageAction.WRITE)})

    assert gateway.deleted == ["temp-access-1"]
    assert not TemporaryStorageAccount.objects.filter(session=session).exists()


@pytest.mark.django_db
def test_every_minted_key_is_revoked_when_persisting_fails(gateway, acme, session):
    with patch.object(
        TemporaryStorageAccount.objects, "bulk_create", side_effect=RuntimeError("database down")
    ):
        with pytest.raises(TemporaryCredentialIssueError):
            _issue(
                session,
                acme,
                {
                    "a": _entries(StorageAction.READ),
                    "b": _entries(StorageAction.WRITE),
                    "c": _entries(StorageAction.DELETE),
                },
            )

    # The rows go in one statement, so none persisted: every minted account is revoked.
    assert sorted(gateway.deleted) == ["temp-access-1", "temp-access-2", "temp-access-3"]
    assert not TemporaryStorageAccount.objects.exists()


@pytest.mark.django_db
def test_a_session_end_reconciles_the_folders_of_all_its_accounts_once(gateway, acme, session):
    _issue(session, acme, {"a": [], "b": _entries(StorageAction.WRITE)})
    reconciler = MagicMock()
    with (
        patch(
            "storage_credentials.services.session_credential_service.StorageReconciler",
            return_value=reconciler,
        ),
        patch("storage_credentials.services.session_credential_service.get_storage_backend"),
    ):
        session_credential_service.revoke_for_session(session.pk)

    # The account of "a" holds only the session's own folder; the folder only the
    # account of "b" could write to must be reconciled as well.
    reconciled = sorted(call.kwargs["prefix"] for call in reconciler.reconcile_tree.call_args_list)
    assert reconciled == ["reports/", f"sessions/{session.pk}/"]
    assert len(gateway.deleted) == 2
