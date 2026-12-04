"""Deleting an organization purges its data in the chat service, and its preview counts it."""

import httpx
import pytest
from loguru import logger as loguru_logger

from rbac.governance import organization_deletion
from rbac.governance.organization_deletion import participants
from rbac.governance.organizations import OrganizationManagementService
from rbac.models import Organization
from tables.clients import ChatInternalClient
from tables.services.chat_organization_deletion import ChatOrganizationDeletion
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

BASE_URL = "http://chat.test"
API_KEY = "test-internal-key"


class FakeChat:
    """The chat service's internal API. The real `ChatInternalClient` talks to it over a mock
    transport, so a recorded request is the request that would go on the wire."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.conversations: dict[int, int] = {}
        self.status_code = 200
        # Raised instead of answering: the chat could not be reached at all.
        self.transport_error: Exception | None = None
        # Sent instead of the expected JSON body with a 200.
        self.unexpected_body: bytes | None = None

    def client(self, **options) -> ChatInternalClient:
        return ChatInternalClient(
            base_url=BASE_URL, api_key=API_KEY, transport=httpx.MockTransport(self._handle), **options
        )

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.transport_error is not None:
            raise self.transport_error
        if self.status_code != 200:
            return httpx.Response(self.status_code, json={"detail": "chat failed"})
        if self.unexpected_body is not None:
            return httpx.Response(200, content=self.unexpected_body)
        org_id = int(request.url.path.rsplit("/", 1)[-1])
        if request.method == "GET":
            return httpx.Response(200, json={"conversations": self.conversations.get(org_id, 0)})
        return httpx.Response(200, json={"deleted": self.conversations.pop(org_id, 0)})

    def purges(self) -> list[str]:
        return [request.url.path for request in self.requests if request.method == "DELETE"]


@pytest.fixture(autouse=True)
def _no_storage_calls(mocker):
    """Storage is a network dependency of the tables participant; stub it."""
    backend = mocker.MagicMock()
    backend.list_all_objects.return_value = []
    mocker.patch("tables.services.organization_deletion.get_storage_backend", return_value=backend)


@pytest.fixture
def chat(settings, monkeypatch):
    """The chat enabled, and the registered chat participant talking to a fake chat."""
    settings.CHAT_ENABLED = True
    fake = FakeChat()
    monkeypatch.setattr(
        organization_deletion,
        "_participants",
        [
            ChatOrganizationDeletion(chat_client=fake.client)
            if isinstance(participant, ChatOrganizationDeletion)
            else participant
            for participant in participants()
        ],
    )
    return fake


@pytest.fixture
def actor(superadmin):
    superadmin.is_superadmin = True
    superadmin.save(update_fields=["is_superadmin"])
    return superadmin


@pytest.fixture
def log_messages():
    messages = []
    sink_id = loguru_logger.add(lambda message: messages.append(message.record["message"]))
    yield messages
    loguru_logger.remove(sink_id)


def _delete(actor, organization):
    return OrganizationManagementService().delete_organization(
        actor=actor, org_id=organization.pk, verification_phrase=f"delete-{organization.name}"
    )


def test_the_chat_participant_is_registered_once_after_app_load():
    kinds = [type(participant) for participant in participants()]

    assert kinds.count(ChatOrganizationDeletion) == 1


@pytest.mark.django_db
def test_the_delete_purges_only_the_deleted_orgs_chat_data_after_commit(
    actor, acme, beta, chat, django_capture_on_commit_callbacks
):
    chat.conversations = {acme.pk: 4, beta.pk: 2}
    acme_id = acme.pk

    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        _delete(actor, acme)
    # Nothing is purged before the delete commits: a rollback must keep the chat data.
    assert chat.purges() == []

    for callback in callbacks:
        callback()

    assert chat.purges() == [f"/chat/internal/v1/organizations/{acme_id}"]
    assert all(request.headers["X-Internal-Api-Key"] == API_KEY for request in chat.requests)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status_code", "transport_error", "unexpected_body"),
    [
        (200, httpx.ConnectError("chat down"), None),
        (200, httpx.ReadTimeout("chat slow"), None),
        (503, None, None),
        (401, None, None),
        (200, None, b"<html>proxy page</html>"),
        (200, None, b'{"purged": 4}'),
    ],
    ids=[
        "unreachable",
        "timed-out",
        "server-error",
        "rejected-key",
        "not-json",
        "unexpected-json",
    ],
)
def test_a_failed_chat_purge_is_logged_and_the_org_stays_deleted(
    actor,
    acme,
    beta,
    chat,
    log_messages,
    django_capture_on_commit_callbacks,
    status_code,
    transport_error,
    unexpected_body,
):
    acme_id = acme.pk
    chat.status_code = status_code
    chat.transport_error = transport_error
    chat.unexpected_body = unexpected_body

    with django_capture_on_commit_callbacks(execute=True):
        _delete(actor, acme)

    assert chat.purges() == [f"/chat/internal/v1/organizations/{acme_id}"]
    assert not Organization.objects.filter(pk=acme_id).exists()
    assert any(
        message.startswith(f"Could not purge the chat data of deleted organization {acme_id}")
        for message in log_messages
    )


@pytest.mark.django_db
def test_the_preview_and_the_delete_report_count_the_orgs_chat_conversations(
    actor, acme, beta, chat
):
    chat.conversations = {acme.pk: 4, beta.pk: 2}

    preview = OrganizationManagementService().preview_delete(actor=actor, org_id=acme.pk)
    report = _delete(actor, acme)

    assert preview.affected_resources["chat_conversations"] == 4
    assert report.affected_resources["chat_conversations"] == 4


@pytest.mark.django_db
def test_an_org_without_chat_conversations_reports_none(actor, acme, beta, chat):
    chat.conversations = {beta.pk: 2}

    preview = OrganizationManagementService().preview_delete(actor=actor, org_id=acme.pk)

    assert "chat_conversations" not in preview.affected_resources


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status_code", "transport_error"),
    [(200, httpx.ConnectError("chat down")), (200, httpx.ReadTimeout("chat slow")), (503, None)],
    ids=["unreachable", "timed-out", "server-error"],
)
def test_a_chat_that_cannot_count_leaves_the_count_out_of_the_preview_and_the_delete(
    actor, acme, beta, chat, log_messages, status_code, transport_error
):
    chat.conversations = {acme.pk: 4}
    chat.status_code = status_code
    chat.transport_error = transport_error

    preview = OrganizationManagementService().preview_delete(actor=actor, org_id=acme.pk)
    report = _delete(actor, acme)

    assert "chat_conversations" not in preview.affected_resources
    assert "chat_conversations" not in report.affected_resources
    assert not Organization.objects.filter(pk=report.organization_id).exists()
    assert f"Could not count the chat conversations of organization {acme.pk}" in log_messages


@pytest.mark.django_db
def test_a_disabled_chat_is_neither_counted_nor_purged(
    actor, acme, beta, chat, settings, django_capture_on_commit_callbacks
):
    settings.CHAT_ENABLED = False
    chat.conversations = {acme.pk: 4}

    preview = OrganizationManagementService().preview_delete(actor=actor, org_id=acme.pk)
    with django_capture_on_commit_callbacks(execute=True):
        _delete(actor, acme)

    assert chat.requests == []
    assert "chat_conversations" not in preview.affected_resources
    assert not Organization.objects.filter(pk=acme.pk).exists()
