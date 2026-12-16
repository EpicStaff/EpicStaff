"""Tests for session_credential_service.

Tests the issuance and persistence of temporary storage credentials for sessions,
test runs and realtime chats, each from a compiled file access.
"""

import re
from datetime import timedelta
from unittest import mock

import pytest
from django.test import TestCase, override_settings

from django.conf import settings

from rbac.models import Organization
from src.shared.models.graph_nodes import EndNodeData, GraphData, PythonNodeData
from src.shared.models.sessions import SessionData
from src.shared.models.storage_scope import StorageAccessEntry, StorageAction, StorageCredentials
from src.shared.models.tools import PythonCodeData
from realtime.models import RealtimeAgentChat
from storage_credentials.exceptions import (
    CredentialScopeValidationError,
    OrgStorageCredentialMissingError,
    TemporaryCredentialIssueError,
)
from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services.org_credential_store import org_credential_store
from storage_credentials.services.session_credential_service import session_credential_service
from tables.models import Graph, PythonCodeResult, Session
from tables.services.machine_file_access.compiler import CompiledFileAccess

EVERY_ACTION = frozenset({StorageAction.READ, StorageAction.WRITE, StorageAction.DELETE})
ACCESS_KEY = "access-key-1"


def _access(*paths: str, actions=EVERY_ACTION) -> CompiledFileAccess:
    return CompiledFileAccess(
        entries=tuple(
            StorageAccessEntry(path=path, allowed_actions=actions, denied_actions=frozenset())
            for path in paths
        )
    )


def _storage_python_node(node_name: str = "storage_python", storage_org_prefix: str = "org_123") -> PythonNodeData:
    """A python node whose code uses storage with the access of `ACCESS_KEY`."""
    return PythonNodeData(
        node_name=node_name,
        python_code=PythonCodeData(
            code="x = 1",
            entrypoint="main",
            use_storage=True,
            storage_org_prefix=storage_org_prefix,
            storage_access_key=ACCESS_KEY,
        ),
        input_map={},
    )


def _session_data(session_id: int, *, access: CompiledFileAccess | None = None, python_nodes=None) -> SessionData:
    graph = GraphData(
        graph_id=1,
        name="test_graph",
        entrypoint="start",
        end_node=EndNodeData(node_name="end", output_map={}),
        python_node_list=python_nodes if python_nodes is not None else [_storage_python_node()],
    )
    return SessionData(
        id=session_id,
        org_id=1,
        audit_retention_days=0,
        graph=graph,
        storage_access_by_key={ACCESS_KEY: list((access or _access("test_path/")).entries)},
    )


def _stub_gateway(mock_gateway_class, access_key: str = "minted_key") -> mock.AsyncMock:
    """Make the patched StorageAdminGateway class hand back one AsyncMock whose
    `create_service_account` call can be inspected. `asyncio.run` is left alone
    so the real coroutine executes and the real policy dict reaches the mock."""
    instance = mock.AsyncMock()
    instance.create_service_account.return_value = (access_key, f"{access_key}_secret")
    mock_gateway_class.return_value = instance
    return instance


def _minted_policy(gateway: mock.AsyncMock) -> dict:
    gateway.create_service_account.assert_awaited_once()
    return gateway.create_service_account.await_args.kwargs["policy"]


def _minted_expiration(gateway: mock.AsyncMock) -> timedelta | None:
    gateway.create_service_account.assert_awaited_once()
    return gateway.create_service_account.await_args.kwargs["expiration"]


def _object_resources(policy: dict) -> list[str]:
    """Resources of the policy statement granting object-level S3 access."""
    return [
        resource
        for statement in policy["Statement"]
        if statement["Effect"] == "Allow" and "s3:GetObject" in statement["Action"]
        for resource in statement["Resource"]
    ]


def _asyncio_run_stub(*credentials: tuple[str, str]):
    """Stand in for asyncio.run: close the coroutine it is handed and return the
    next (access_key, secret_key) pair, so no coroutine is left un-awaited.

    One pair per expected call -- TemporaryStorageAccount.access_key is unique,
    so consecutive calls must mint distinct keys.
    """
    remaining = iter(credentials)

    def run(coroutine):
        coroutine.close()
        return [next(remaining)]

    return run


def _stub_org_credentials(mock_org_store) -> None:
    org_creds = mock.MagicMock()
    org_creds.access_key = "org_access_key"
    org_creds.secret_key = "org_secret_key"
    mock_org_store.get.return_value = org_creds


class TestIssueSessionAccountsNoStorage(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Test Org")
        self.graph = Graph.objects.create(org=self.org, name="Test Graph")
        self.session = Session.objects.create(
            graph=self.graph, status=Session.SessionStatus.PENDING
        )

    def test_a_session_without_storage_code_gets_no_account(self):
        session_data = _session_data(self.session.id, python_nodes=[])

        result = session_credential_service.issue_session_accounts(
            session_data=session_data, session_orm=self.session, org=self.org,
        )

        assert result == {}
        assert not TemporaryStorageAccount.objects.filter(session=self.session).exists()


class TestIssueSessionAccountsWithStorage(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Test Org")
        self.graph = Graph.objects.create(org=self.org, name="Test Graph")
        self.session = Session.objects.create(
            graph=self.graph, status=Session.SessionStatus.PENDING
        )

    @mock.patch("storage_credentials.services.session_credential_service.asyncio.run")
    @mock.patch("storage_credentials.services.session_credential_service.org_credential_store")
    def test_issue_session_accounts_mints_and_persists_credentials(
        self, mock_org_store, mock_asyncio_run
    ):
        mock_asyncio_run.side_effect = _asyncio_run_stub(("test_access_key_123", "test_secret_key_456"))
        _stub_org_credentials(mock_org_store)

        result = session_credential_service.issue_session_accounts(
            session_data=_session_data(self.session.id),
            session_orm=self.session,
            org=self.org,
        )

        assert list(result) == [ACCESS_KEY]
        assert isinstance(result[ACCESS_KEY], StorageCredentials)
        assert result[ACCESS_KEY].access_key == "test_access_key_123"
        assert result[ACCESS_KEY].secret_key == "test_secret_key_456"
        temp_account = TemporaryStorageAccount.objects.get(session=self.session)
        assert temp_account.access_key == "test_access_key_123"
        assert temp_account.granted_folders == [f"sessions/{self.session.id}/", "test_path/"]

    @mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
    def test_a_key_the_session_carries_no_entries_for_gets_nothing(self, mock_gateway_class):
        session_data = _session_data(self.session.id)
        session_data.storage_access_by_key = {}

        with pytest.raises(CredentialScopeValidationError):
            session_credential_service.issue_session_accounts(
                session_data=session_data, session_orm=self.session, org=self.org
            )

        mock_gateway_class.assert_not_called()
        assert not TemporaryStorageAccount.objects.filter(session=self.session).exists()

    @mock.patch("storage_credentials.services.session_credential_service.asyncio.run")
    @mock.patch("storage_credentials.services.session_credential_service.org_credential_store")
    def test_db_write_failure_raises_exception(self, mock_org_store, mock_asyncio_run):
        """A DB write failure must surface as the domain exception, and the
        raw DB error text must stay out of the client-facing detail -- DRF
        renders `detail` verbatim, and an IntegrityError can embed the
        access_key value."""
        mock_asyncio_run.side_effect = _asyncio_run_stub(("test_access", "test_secret"))
        _stub_org_credentials(mock_org_store)

        with mock.patch(
            "storage_credentials.models.TemporaryStorageAccount.objects.bulk_create",
            side_effect=Exception("DB write failed: Key (access_key)=(test_access) already exists"),
        ):
            with pytest.raises(TemporaryCredentialIssueError) as exc_info:
                session_credential_service.issue_session_accounts(
                    session_data=_session_data(self.session.id), session_orm=self.session, org=self.org,
                )

        detail = str(exc_info.value)
        assert detail == TemporaryCredentialIssueError.default_detail
        assert "DB write failed" not in detail
        assert "test_access" not in detail

    @mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
    def test_repeated_calls_in_same_process_no_event_loop_error(self, mock_gateway_class):
        """Repeated calls in the same process don't fail with event loop errors.

        asyncio.run() is NOT mocked here -- it runs for real, twice, each
        creating and closing its own event loop. Only the storage backend
        (StorageAdminGateway) is mocked.
        """
        credentials = iter([("access1", "secret1"), ("access2", "secret2")])

        def make_gateway_instance(**kwargs):
            instance = mock.AsyncMock()
            instance.create_service_account.return_value = next(credentials)
            return instance

        mock_gateway_class.side_effect = make_gateway_instance
        second_session = Session.objects.create(
            graph=self.graph, status=Session.SessionStatus.PENDING
        )

        with mock.patch(
            "storage_credentials.services.session_credential_service.org_credential_store"
        ) as mock_org_store:
            _stub_org_credentials(mock_org_store)

            first_result = session_credential_service.issue_session_accounts(
                session_data=_session_data(self.session.id),
                session_orm=self.session,
                org=self.org,
            )
            second_result = session_credential_service.issue_session_accounts(
                session_data=_session_data(second_session.id),
                session_orm=second_session,
                org=self.org,
            )

        assert first_result[ACCESS_KEY].access_key == "access1"
        assert second_result[ACCESS_KEY].access_key == "access2"
        assert mock_gateway_class.call_count == 2


    @mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
    def test_an_org_without_its_storage_credential_gets_the_missing_credential_error(self, mock_gateway_class):
        org_credential_store.save(org=self.org, access_key="org_access_key", secret_key="org_secret_key")
        org_credential_store.delete(org_id=self.org.id)

        with pytest.raises(OrgStorageCredentialMissingError):
            session_credential_service.issue_session_accounts(
                session_data=_session_data(self.session.id), session_orm=self.session, org=self.org
            )

        mock_gateway_class.assert_not_called()
        assert not TemporaryStorageAccount.objects.exists()


@mock.patch("storage_credentials.services.session_credential_service.org_credential_store")
@mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
class TestMintedPolicyIsOrgPrefixed(TestCase):
    """Every path must scope the minted account under the prefix of the org
    whose credentials do the minting -- never under a prefix carried by the
    graph/tool data, which an attacker controlling a node could point at
    another organization."""

    def setUp(self):
        self.org = Organization.objects.create(name="Minting Org")
        self.graph = Graph.objects.create(org=self.org, name="Test Graph")
        self.session = Session.objects.create(
            graph=self.graph, status=Session.SessionStatus.PENDING
        )

    def test_session_policy_is_scoped_under_minting_org_prefix(
        self, mock_gateway_class, mock_org_store
    ):
        _stub_org_credentials(mock_org_store)
        gateway = _stub_gateway(mock_gateway_class, "session_key")

        session_credential_service.issue_session_accounts(
            session_data=_session_data(self.session.id, access=_access("flow_files/")),
            session_orm=self.session,
            org=self.org,
        )

        # The session's own folder is always part of the account, next to the list's files.
        assert _object_resources(_minted_policy(gateway)) == [
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/flow_files/*",
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/sessions/{self.session.id}/*",
        ]

    def test_session_policy_ignores_node_declared_org_prefix_of_another_org(
        self, mock_gateway_class, mock_org_store
    ):
        """A node claiming `storage_org_prefix="org_999"` must not widen the
        minted account beyond the minting org's own prefix."""
        _stub_org_credentials(mock_org_store)
        gateway = _stub_gateway(mock_gateway_class, "hostile_prefix_key")

        session_credential_service.issue_session_accounts(
            session_data=_session_data(
                self.session.id,
                access=_access("victim_files/"),
                python_nodes=[_storage_python_node(storage_org_prefix="org_999")],
            ),
            session_orm=self.session,
            org=self.org,
        )

        resources = _object_resources(_minted_policy(gateway))
        assert resources == [
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/sessions/{self.session.id}/*",
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/victim_files/*",
        ]
        assert not any("org_999" in resource for resource in resources)

    def test_test_run_policy_is_scoped_under_minting_org_prefix(
        self, mock_gateway_class, mock_org_store
    ):
        _stub_org_credentials(mock_org_store)
        gateway = _stub_gateway(mock_gateway_class, "test_run_key")
        python_code_result = PythonCodeResult.objects.create(
            execution_id="exec-org-prefix", org=self.org
        )

        credentials = session_credential_service.issue_for_test_run(
            python_code_result,
            access=CompiledFileAccess(entries=()),
            org_id=self.org.id,
            own_paths=["test-runs/exec-org-prefix/"],
        )

        assert credentials.access_key == "test_run_key"
        assert _object_resources(_minted_policy(gateway)) == [
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}"
            f"/org_{self.org.id}/test-runs/exec-org-prefix/*"
        ]
        assert TemporaryStorageAccount.objects.filter(
            python_code_result=python_code_result, access_key="test_run_key"
        ).exists()

    def test_realtime_chat_policy_is_scoped_under_minting_org_prefix(
        self, mock_gateway_class, mock_org_store
    ):
        _stub_org_credentials(mock_org_store)
        gateway = _stub_gateway(mock_gateway_class, "realtime_key")
        chat = RealtimeAgentChat.objects.create(connection_key="conn-org-prefix")

        credentials = session_credential_service.issue_for_realtime_chat(
            chat, access=_access("shared/notes.txt"), org_id=self.org.id
        )

        assert credentials.access_key == "realtime_key"
        assert _object_resources(_minted_policy(gateway)) == [
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/shared/notes.txt"
        ]
        assert TemporaryStorageAccount.objects.filter(
            realtime_agent_chat=chat, access_key="realtime_key"
        ).exists()


@mock.patch("storage_credentials.services.session_credential_service.org_credential_store")
@mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
class TestTemporaryCredentialExpiration(TestCase):
    """`STORAGE_TEMP_CREDENTIALS_TTL_HOURS <= 0` means "no expiration", which
    the storage backend expresses as an omitted `expiration` field -- not as a
    ~100-year timedelta, which the backend rejects outright."""

    def setUp(self):
        self.org = Organization.objects.create(name="TTL Org")

    def test_ttl_sets_the_lifetime_and_zero_or_less_means_none(self, mock_gateway_class, mock_org_store):
        _stub_org_credentials(mock_org_store)
        for ttl_hours, expected in ((0, None), (-1, None), (6, timedelta(hours=6))):
            with self.subTest(ttl_hours=ttl_hours), override_settings(STORAGE_TEMP_CREDENTIALS_TTL_HOURS=ttl_hours):
                gateway = _stub_gateway(mock_gateway_class, f"key_{ttl_hours}")
                # A run gets one temporary account, so each row is its own run.
                python_code_result = PythonCodeResult.objects.create(
                    execution_id=f"exec-ttl-{ttl_hours}", org=self.org
                )

                session_credential_service.issue_for_test_run(
                    python_code_result,
                    access=_access("reports/"),
                    org_id=self.org.id,
                    own_paths=[],
                )

                assert _minted_expiration(gateway) == expected


@mock.patch("storage_credentials.services.session_credential_service.org_credential_store")
@mock.patch("storage_credentials.services.session_credential_service.StorageAdminGateway")
class TestBadPathsAreRejected(TestCase):
    """A path that escapes the org prefix, or nothing to allow at all, must stop the
    mint before the storage backend is contacted and before any
    TemporaryStorageAccount row exists."""

    def setUp(self):
        self.org = Organization.objects.create(name="Scope Org")
        self.python_code_result = PythonCodeResult.objects.create(
            execution_id="exec-scope", org=self.org
        )

    def _issue(self, *paths: str, own_paths=()) -> None:
        session_credential_service.issue_for_test_run(
            self.python_code_result,
            access=_access(*paths),
            org_id=self.org.id,
            own_paths=list(own_paths),
        )

    def test_bad_paths_are_rejected_before_storage_is_contacted(self, mock_gateway_class, mock_org_store):
        for paths, message in (
            (["../org_999/secrets/"], "isn't allowed"),
            (["reports/../../org_999/"], "isn't allowed"),
            ([], "This run has no files it may use."),
            (["   "], "isn't allowed"),
            # Normalization would change it: the ceiling judged the path as written.
            (["/escaped/"], "isn't allowed"),
        ):
            with self.subTest(paths=paths):
                with pytest.raises(CredentialScopeValidationError, match=re.escape(message)):
                    self._issue(*paths)

                mock_gateway_class.assert_not_called()
                assert not TemporaryStorageAccount.objects.filter(
                    python_code_result=self.python_code_result
                ).exists()

    def test_a_run_without_an_organization_is_refused_before_storage_is_contacted(
        self, mock_gateway_class, mock_org_store
    ):
        for org_id in (None, 0):
            with self.subTest(org_id=org_id):
                with pytest.raises(
                    CredentialScopeValidationError, match="isn't set up for file storage"
                ):
                    session_credential_service.issue_for_test_run(
                        self.python_code_result,
                        access=_access("reports/"),
                        org_id=org_id,
                        own_paths=["test-runs/1/"],
                    )

                mock_gateway_class.assert_not_called()
                mock_org_store.get.assert_not_called()

    def test_a_run_with_an_own_folder_and_an_empty_list_is_granted_only_its_own_folder(
        self, mock_gateway_class, mock_org_store
    ):
        _stub_org_credentials(mock_org_store)
        gateway = _stub_gateway(mock_gateway_class, "own_folder_key")

        self._issue(own_paths=["sessions/9/"])

        assert _object_resources(_minted_policy(gateway)) == [
            f"arn:aws:s3:::{settings.STORAGE_BUCKET_NAME}/org_{self.org.id}/sessions/9/*"
        ]
