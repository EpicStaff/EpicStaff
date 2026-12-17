"""Deleting an owner (session, test run, realtime chat) revokes its temporary storage accounts.

The account rows cascade away with their owner, and every `revoke_for_*` path finds
accounts through the owner row, so without this nothing ever asks the storage backend to
delete the service account. With `STORAGE_TEMP_CREDENTIALS_TTL_HOURS <= 0` that account
never expires, so the key would keep working with no row left to track it.

The storage backend is the external side effect, so the gateway is the one thing
replaced. The revoke runs after the deleting transaction commits, hence
`django_capture_on_commit_callbacks(execute=True)`.
"""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from django.db import transaction

from rbac.access.builtin_roles import BuiltInRoleSeeder
from rbac.models import OrganizationUser, Role
from rbac.models.enums import BuiltInRole
from rest_framework.test import APIClient
from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, PythonCodeResult, Session
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.redis_service import RedisService

GATEWAY_PATH = "storage_credentials.services.session_credential_service.StorageAdminGateway"
ORG_CREDENTIAL_STORE_GET = (
    "storage_credentials.services.session_credential_service.org_credential_store.get"
)
BULK_DELETE_URL = "/api/sessions/bulk_delete/"
RUNNING = Session.SessionStatus.RUN


def _org_creds(org_id: int):
    creds = MagicMock()
    creds.access_key = f"org-{org_id}-access"
    creds.secret_key = f"org-{org_id}-secret"
    return creds


@pytest.fixture
def backend():
    """The storage backend as the service sees it: a gateway per org's own credentials.

    Yields the gateway class mock; `backend.return_value` is the gateway instance.
    """
    instance = AsyncMock()
    instance.delete_service_account = AsyncMock()
    instance.close = AsyncMock()
    with (
        patch(GATEWAY_PATH, return_value=instance) as gateway_class,
        patch(ORG_CREDENTIAL_STORE_GET, side_effect=lambda org_id: _org_creds(org_id)),
    ):
        yield gateway_class


@pytest.fixture(autouse=True)
def no_stop_session_publish():
    """Deleting an open session schedules a stop over Redis; that is not under test here."""
    with patch.object(RedisService, "publish_stop_session", autospec=True, return_value=1):
        yield


@pytest.fixture(autouse=True)
def keys_never_expire(settings):
    """The case the ticket is about: an account that would never expire by itself."""
    settings.STORAGE_TEMP_CREDENTIALS_TTL_HOURS = 0


def _revoked_keys(backend) -> list[str]:
    return [call.args[0] for call in backend.return_value.delete_service_account.await_args_list]


def _orgs_used(backend) -> set[str]:
    return {call.kwargs["access_key"] for call in backend.call_args_list}


def _session(org, request):
    return Session.objects.create(
        graph=Graph.objects.create(org=org, name="Owner Delete Graph"), status=RUNNING
    )


def _test_run(org, request):
    return PythonCodeResult.objects.create(
        execution_id="exec-owner-delete-1", org_id=org.id, status=PythonCodeResult.Status.PENDING
    )


def _realtime_chat(org, request):
    return request.getfixturevalue("realtime_chat")


OWNER_FIELDS = {
    _session: "session",
    _test_run: "python_code_result",
    _realtime_chat: "realtime_agent_chat",
}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_owner",
    [_session, _test_run, _realtime_chat],
    ids=["session", "test-run", "realtime-chat"],
)
def test_deleting_an_owner_revokes_its_service_account(
    org, backend, request, make_owner, django_capture_on_commit_callbacks
):
    owner = make_owner(org, request)
    account = TemporaryStorageAccount.objects.create(
        access_key="owner-delete-key", **{OWNER_FIELDS[make_owner]: owner}
    )

    with django_capture_on_commit_callbacks(execute=True):
        owner.delete()

    assert _revoked_keys(backend) == ["owner-delete-key"]
    assert _orgs_used(backend) == {f"org-{org.id}-access"}
    assert not TemporaryStorageAccount.objects.filter(pk=account.pk).exists()


@pytest.fixture
def org_admin_client(org, django_user_model):
    if not Role.objects.filter(is_built_in=True).exists():
        BuiltInRoleSeeder().seed()
    user = django_user_model.objects.create_user(
        email="owner-delete-admin@example.com", password="StrongPass123!"
    )
    role = Role.objects.get(name=BuiltInRole.ORG_ADMIN, is_built_in=True, org__isnull=True)
    OrganizationUser.objects.create(user=user, org=org, role=role)
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.mark.django_db
def test_bulk_deleting_running_sessions_revokes_all_their_accounts(
    org, backend, org_admin_client, django_capture_on_commit_callbacks
):
    graph = Graph.objects.create(org=org, name="Bulk Delete Graph")
    one_account = Session.objects.create(graph=graph, status=RUNNING)
    two_accounts = Session.objects.create(graph=graph, status=RUNNING)
    TemporaryStorageAccount.objects.create(session=one_account, access_key="bulk-key-1")
    TemporaryStorageAccount.objects.create(session=two_accounts, access_key="bulk-key-2a")
    TemporaryStorageAccount.objects.create(session=two_accounts, access_key="bulk-key-2b")

    with django_capture_on_commit_callbacks(execute=True):
        response = org_admin_client.post(
            BULK_DELETE_URL, {"ids": [one_account.id, two_accounts.id]}, format="json"
        )

    assert response.status_code == 200, response.data
    assert sorted(_revoked_keys(backend)) == ["bulk-key-1", "bulk-key-2a", "bulk-key-2b"]
    assert _orgs_used(backend) == {f"org-{org.id}-access"}
    assert not TemporaryStorageAccount.objects.filter(
        session_id__in=[one_account.id, two_accounts.id]
    ).exists()


@pytest.mark.django_db
def test_purging_a_binned_flow_revokes_the_accounts_of_its_sessions(
    org, backend, django_capture_on_commit_callbacks
):
    flow = Graph.objects.create(org=org, name="Purged Flow")
    running = Session.objects.create(graph=flow, status=RUNNING)
    finished = Session.objects.create(graph=flow, status=Session.SessionStatus.END)
    TemporaryStorageAccount.objects.create(session=running, access_key="purge-key-running")
    TemporaryStorageAccount.objects.create(session=finished, access_key="purge-key-finished")
    flow.delete()
    binned_flow = Graph.all_objects.get(pk=flow.pk)

    with django_capture_on_commit_callbacks(execute=True):
        PurgeService.purge(binned_flow, actor="test")

    assert sorted(_revoked_keys(backend)) == ["purge-key-finished", "purge-key-running"]
    assert not TemporaryStorageAccount.objects.filter(
        session_id__in=[running.id, finished.id]
    ).exists()


@pytest.mark.django_db
def test_an_owner_delete_that_rolls_back_revokes_nothing(
    org, backend, request, django_capture_on_commit_callbacks
):
    session = _session(org, request)
    account = TemporaryStorageAccount.objects.create(session=session, access_key="rollback-key")

    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(RuntimeError):
            with transaction.atomic():
                session.delete()
                raise RuntimeError("the deleting transaction fails")

    backend.return_value.delete_service_account.assert_not_awaited()
    assert TemporaryStorageAccount.objects.filter(pk=account.pk).exists()


@pytest.mark.django_db
def test_a_backend_error_while_revoking_does_not_fail_the_owner_delete(
    org, backend, request, django_capture_on_commit_callbacks
):
    backend.return_value.delete_service_account.side_effect = RuntimeError("storage is down")
    session = _session(org, request)
    TemporaryStorageAccount.objects.create(session=session, access_key="backend-error-key")

    with django_capture_on_commit_callbacks(execute=True):
        session.delete()

    assert _revoked_keys(backend) == ["backend-error-key"]
    assert not Session.objects.filter(pk=session.pk).exists()


@pytest.mark.django_db
def test_a_session_without_a_graph_is_deleted_without_a_revoke(
    backend, django_capture_on_commit_callbacks
):
    """No graph means no reachable org, so there are no credentials to revoke with."""
    session = Session.objects.create(graph=None, status=RUNNING)
    TemporaryStorageAccount.objects.create(session=session, access_key="no-graph-key")

    with django_capture_on_commit_callbacks(execute=True):
        session.delete()

    backend.return_value.delete_service_account.assert_not_awaited()
    assert not Session.objects.filter(pk=session.pk).exists()
