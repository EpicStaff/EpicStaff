"""Chat service: a desk answers a visitor through its flow, end to end.

Opt-in (`run_e2e.py --with-chat`, marker `chat`); skipped when the stack has no chat service.
The operator API (`/chat/operator/v1`) takes the operator's JWT and organization; the public
visitor API (`/chat/public/v1`) takes the desk's public key, then a visitor token, and checks
the request's Origin against the desk's allowed origins. A message starts a run of the desk's
flow through Django; the flow's `reply` comes back as an assistant message.

The flow is Start (`user_message`, `chat_history`: the chat contract) -> Python (echoes the
message) -> End (`reply`), so the answer is known without an LLM.
"""

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.flows import CreatedFlow, create_flow
from helpers.polling import poll
from helpers.redaction import register_secret

pytestmark = pytest.mark.chat

OPERATOR_API = "/chat/operator/v1"
PUBLIC_API = "/chat/public/v1"
# The desk accepts visitors from this page origin only.
VISITOR_ORIGIN = "http://localhost"
# A run on the mock-free echo flow takes seconds; the reply comes through a signed callback.
REPLY_TIMEOUT_SECONDS = 120
ECHO_PREFIX = "echo: "
ECHO_CODE = f"def main(user_message):\n    return {ECHO_PREFIX!r} + user_message\n"
NODE_SPACING = 400


@dataclass(frozen=True)
class Desk:
    binding: dict
    public_key: str


def echo_flow_payload(graph_id: int, save_version: int) -> dict:
    start_temp_id, python_temp_id, end_temp_id = (str(uuid.uuid4()) for _ in range(3))
    return {
        "save_version": save_version,
        "start_node_list": [
            {
                "temp_id": start_temp_id,
                "graph": graph_id,
                "variables": {"chat_history": [], "user_message": ""},
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "python_node_list": [
            {
                "temp_id": python_temp_id,
                "graph": graph_id,
                "node_name": "e2e_echo",
                "input_map": {"user_message": "variables.user_message"},
                "output_variable_path": "variables.reply",
                "python_code": {"code": ECHO_CODE, "entrypoint": "main", "libraries": []},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {"reply": "variables.reply"},
                "metadata": {"position": {"x": 2 * NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [
            {"graph": graph_id, "start_temp_id": start_temp_id, "end_temp_id": python_temp_id},
            {"graph": graph_id, "start_temp_id": python_temp_id, "end_temp_id": end_temp_id},
        ],
    }


@pytest.fixture(scope="module")
def chat_enabled(superadmin_client: ApiClient) -> None:
    if not superadmin_client.get("/api/system-info/").json()["features"].get("chats"):
        pytest.skip("the chat service is off on this stack: run with `run_e2e.py --with-chat`")


@pytest.fixture(scope="module")
def echo_flow(chat_enabled: None, superadmin_client: ApiClient) -> CreatedFlow:
    return create_flow(superadmin_client, f"e2e-chat-echo-{unique_suffix()}", echo_flow_payload)


@pytest.fixture(scope="module")
def desk(superadmin_client: ApiClient, echo_flow: CreatedFlow) -> Desk:
    binding = superadmin_client.post(
        f"{OPERATOR_API}/bindings",
        json={
            "name": f"e2e-desk-{unique_suffix()}",
            "graph_id": echo_flow.graph_id,
            "allowed_origins": [VISITOR_ORIGIN],
        },
        expect=201,
    ).json()
    # The flow meets the chat contract (Start takes `user_message` and `chat_history`, End gives `reply`).
    assert binding["contract_errors"] == [], binding["contract_errors"]
    return Desk(binding=binding, public_key=register_secret(binding["public_key"]))


@pytest.fixture
def visitor_client() -> Iterator[ApiClient]:
    client = ApiClient(BASE_URL, {"Origin": VISITOR_ORIGIN}, "chat-visitor")
    yield client
    client.close()


def start_conversation(client: ApiClient, desk: Desk) -> tuple[str, ApiClient]:
    """Open a conversation; return its id and a client carrying its visitor token."""
    body = client.post(f"{PUBLIC_API}/conversations", json={"public_key": desk.public_key}, expect=201).json()
    token = register_secret(body["visitor_token"])
    conversation_client = ApiClient(
        BASE_URL, {"Origin": VISITOR_ORIGIN, "Authorization": f"Bearer {token}"}, "chat-conversation"
    )
    return str(body["conversation_id"]), conversation_client


def test_desk_answers_a_visitor_through_its_flow(visitor_client: ApiClient, desk: Desk) -> None:
    conversation_id, conversation = start_conversation(visitor_client, desk)
    try:
        question = f"hello {unique_suffix()}"
        sent = conversation.post(
            f"{PUBLIC_API}/conversations/{conversation_id}/messages", json={"content": question}, expect=202
        ).json()
        assert sent["state"] == "processing", sent

        messages = poll(
            lambda: conversation.get(f"{PUBLIC_API}/conversations/{conversation_id}/messages").json(),
            lambda found: any(message["role"] == "assistant" for message in found),
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"the desk's flow to answer in conversation {conversation_id}",
        )
        replies = [message["content"] for message in messages if message["role"] == "assistant"]
        assert replies == [ECHO_PREFIX + question], messages
    finally:
        conversation.close()


def test_operator_sees_the_visitor_conversation(
    superadmin_client: ApiClient, visitor_client: ApiClient, desk: Desk
) -> None:
    conversation_id, conversation = start_conversation(visitor_client, desk)
    try:
        # An operator's lists show a conversation once the visitor has written in it.
        conversation.post(
            f"{PUBLIC_API}/conversations/{conversation_id}/messages", json={"content": "anyone there?"}, expect=202
        )
    finally:
        conversation.close()

    def bot_section_ids() -> set[str]:
        page = superadmin_client.get(
            f"{OPERATOR_API}/conversations", params={"section": "bot", "binding": desk.binding["id"]}
        ).json()
        return {str(item["id"]) for item in page["results"]}

    poll(
        bot_section_ids,
        lambda listed: conversation_id in listed,
        timeout=REPLY_TIMEOUT_SECONDS,
        describe=f"conversation {conversation_id} to be listed for the operator",
    )


def test_visitor_from_another_origin_is_refused(desk: Desk) -> None:
    stranger = ApiClient(BASE_URL, {"Origin": "http://not-allowed.example"}, "chat-stranger")
    try:
        stranger.post(f"{PUBLIC_API}/conversations", json={"public_key": desk.public_key}, expect=403)
    finally:
        stranger.close()


def test_ended_conversation_takes_no_more_messages(visitor_client: ApiClient, desk: Desk) -> None:
    conversation_id, conversation = start_conversation(visitor_client, desk)
    try:
        ended = conversation.post(f"{PUBLIC_API}/conversations/{conversation_id}/end", expect=200).json()
        assert ended["status"] == "closed", ended
        refused = conversation.post(
            f"{PUBLIC_API}/conversations/{conversation_id}/messages", json={"content": "still there?"}, expect=409
        ).json()
        assert refused["errors"][0]["code"] == "conversation_closed", refused
    finally:
        conversation.close()
