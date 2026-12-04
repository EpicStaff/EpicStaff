"""Operator inbox stream: a visitor's activity reaches the operator as server-sent events.

Opt-in (`run_e2e.py --with-chat`, marker `chat`). The stream (`GET /chat/operator/v1/inbox/stream`)
takes a single-use ticket minted with the operator's JWT (EventSource cannot send headers), starts
from "now" and sends `ready` once subscribed (`fixtures/chat.py`: `inbox_watcher`). Each event is
stored before it is sent: `message.created` carries the message and its conversation id,
`conversation.updated` the conversation's inbox row, `conversation.closed` the close reason.

The stream has no end, so the watcher reads on a background thread while the test acts, and the
test polls what arrived.
"""

import pytest

from helpers.api import BASE_URL, ApiClient
from helpers.bootstrap import unique_suffix
from helpers.chat import (
    OPERATOR_API,
    PUBLIC_API,
    REPLY_TIMEOUT_SECONDS,
    Desk,
    InboxWatcher,
    assert_chat_error,
    send_visitor_message,
    start_conversation,
)
from helpers.polling import poll

# Every test skips unless the stack runs the chat service, also those that need no other chat fixture.
pytestmark = [pytest.mark.chat, pytest.mark.usefixtures("chat_enabled")]


def test_inbox_stream_reports_a_visitor_message_and_the_close(
    inbox_watcher: InboxWatcher, visitor_client: ApiClient, desk: Desk
) -> None:
    conversation_id, conversation = start_conversation(visitor_client, desk)
    try:
        question = f"anyone there {unique_suffix()}?"
        send_visitor_message(conversation, conversation_id, question)

        created = poll(
            lambda: inbox_watcher.payloads("message.created", conversation_id),
            lambda payloads: any(payload["role"] == "user" for payload in payloads),
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"message.created for the visitor's message in {conversation_id}",
        )
        [visitor_message] = [payload for payload in created if payload["role"] == "user"]
        assert visitor_message["content"] == question
        updated = poll(
            lambda: inbox_watcher.payloads("conversation.updated", conversation_id),
            bool,
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"conversation.updated for {conversation_id}",
        )
        assert updated[-1]["binding_id"] == desk.binding["id"]
        assert updated[-1]["status"] == "open"

        ended = conversation.post(f"{PUBLIC_API}/conversations/{conversation_id}/end", expect=200).json()
        assert ended["status"] == "closed", ended
        closed = poll(
            lambda: inbox_watcher.payloads("conversation.closed", conversation_id),
            bool,
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"conversation.closed for {conversation_id}",
        )
        assert closed[0]["close_reason"] == "ended"
        # The close is also the conversation's last inbox row.
        last = poll(
            lambda: inbox_watcher.payloads("conversation.updated", conversation_id)[-1],
            lambda row: row["status"] == "closed",
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"conversation.updated with status closed for {conversation_id}",
        )
        assert last["close_reason"] == "ended"
    finally:
        conversation.close()


def test_inbox_stream_reports_the_flow_reply(
    inbox_watcher: InboxWatcher, visitor_client: ApiClient, desk: Desk
) -> None:
    conversation_id, conversation = start_conversation(visitor_client, desk)
    try:
        send_visitor_message(conversation, conversation_id, "ping")
        poll(
            lambda: inbox_watcher.payloads("message.created", conversation_id),
            lambda payloads: any(payload["role"] == "assistant" for payload in payloads),
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"message.created for the flow's reply in {conversation_id}",
        )
    finally:
        conversation.close()


def test_inbox_stream_refuses_a_missing_or_unknown_ticket(chat_enabled: None) -> None:
    anonymous = ApiClient.anonymous(BASE_URL)
    try:
        refused = anonymous.get(f"{OPERATOR_API}/inbox/stream", expect=None)
        assert_chat_error(refused, 401, "invalid_token")
        refused = anonymous.get(f"{OPERATOR_API}/inbox/stream", params={"ticket": "not-a-ticket"}, expect=None)
        assert_chat_error(refused, 401, "invalid_token")
    finally:
        anonymous.close()
