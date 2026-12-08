"""Chat service: a desk answers a visitor through its flow, end to end.

Opt-in (`run_e2e.py --with-chat`, marker `chat`); skipped when the stack has no chat service.
The operator API (`/chat/operator/v1`) takes the operator's JWT and organization; the public
visitor API (`/chat/public/v1`) takes the desk's public key, then a visitor token, and checks
the request's Origin against the desk's allowed origins. A message starts a run of the desk's
flow through Django; the flow's `reply` comes back as an assistant message.

The flow is Start (`user_message`, `chat_history`: the chat contract) -> Python (echoes the
message) -> End (`reply`), so the answer is known without an LLM. The flow, the desk and the
visitor client come from `fixtures/chat.py`; the helpers from `helpers/chat.py`.
"""

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.chat import (
    ECHO_PREFIX,
    OPERATOR_API,
    PUBLIC_API,
    REPLY_TIMEOUT_SECONDS,
    Desk,
    start_conversation,
)
from helpers.polling import poll

# Every test skips unless the stack runs the chat service, also those that need no other chat fixture.
pytestmark = [pytest.mark.chat, pytest.mark.usefixtures("chat_enabled")]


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
