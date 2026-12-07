"""Chat resources shared by the chat test files (opt-in: `run_e2e.py --with-chat`).

superadmin_client -> chat_enabled -> echo_flow -> desk
visitor_client: a public-API client that sends the desk's allowed Origin
inbox_watcher: the operator inbox stream, subscribed and past its `ready` event
"""

from collections.abc import Iterator

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.chat import VISITOR_ORIGIN, Desk, InboxWatcher, create_desk, echo_flow_payload
from helpers.flows import CreatedFlow, create_flow
from helpers.redaction import Secret


@pytest.fixture(scope="session")
def chat_enabled(superadmin_client: ApiClient) -> None:
    if not superadmin_client.get("/api/system-info/").json()["features"].get("chats"):
        pytest.skip("the chat service is off on this stack: run with `run_e2e.py --with-chat`")


@pytest.fixture(scope="session")
def echo_flow(chat_enabled: None, superadmin_client: ApiClient) -> CreatedFlow:
    return create_flow(superadmin_client, f"e2e-chat-echo-{unique_suffix()}", echo_flow_payload)


@pytest.fixture(scope="session")
def desk(superadmin_client: ApiClient, echo_flow: CreatedFlow) -> Desk:
    created = create_desk(superadmin_client, echo_flow.graph_id)
    # The flow meets the chat contract (Start takes `user_message` and `chat_history`, End gives `reply`).
    assert created.binding["contract_errors"] == [], created.binding["contract_errors"]
    return created


@pytest.fixture
def visitor_client() -> Iterator[ApiClient]:
    client = ApiClient(BASE_URL, {"Origin": VISITOR_ORIGIN}, "chat-visitor")
    yield client
    client.close()


@pytest.fixture
def inbox_watcher(
    chat_enabled: None, superadmin_client: ApiClient, superadmin_access_token: Secret, org_id: int
) -> Iterator[InboxWatcher]:
    """The inbox stream of the superadmin in the bootstrap org, open and past its `ready` event."""
    watcher = InboxWatcher(ApiClient.with_jwt(BASE_URL, superadmin_access_token, org_id))
    try:
        yield watcher.start(superadmin_client)
    finally:
        watcher.close()
