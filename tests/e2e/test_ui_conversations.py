"""Browser journey for the operator's Conversations page (`/chat-bindings/<desk id>`).

Opt-in (`run_e2e.py --with-chat`, markers `chat` and `ui`). A visitor writes to a desk through the
public API and the desk's echo flow answers; the operator then finds the conversation in the
desk's Bot section, opens it and reads both messages. Taking the conversation over switches it to
human mode: the reply field replaces the take-over call, and a reply sent from it reaches the
visitor. Every step is confirmed on the server through the operator and public APIs; toasts are
not waited for.
"""

from collections.abc import Iterator

import pytest
from playwright.sync_api import Page, expect

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.chat import (
    ECHO_PREFIX,
    OPERATOR_API,
    PUBLIC_API,
    REPLY_TIMEOUT_SECONDS,
    Desk,
    create_desk,
    send_visitor_message,
    start_conversation,
)
from helpers.flows import CreatedFlow
from helpers.polling import poll

pytestmark = [pytest.mark.chat, pytest.mark.ui, pytest.mark.usefixtures("chat_enabled")]

# Taking over and replying are two requests behind clicks; short, but longer than expect's default on a loaded host.
ACTION_TIMEOUT_MILLISECONDS = 15_000


@pytest.fixture
def ui_desk(superadmin_client: ApiClient, echo_flow: CreatedFlow) -> Iterator[Desk]:
    """A desk of its own, so its Conversations page lists this test's conversation only."""
    created = create_desk(superadmin_client, echo_flow.graph_id)
    yield created
    superadmin_client.delete(f"{OPERATOR_API}/bindings/{created.binding['id']}", expect=204)


def test_operator_opens_a_conversation_and_takes_it_over(
    superadmin_page: Page, superadmin_client: ApiClient, visitor_client: ApiClient, ui_desk: Desk
) -> None:
    page = superadmin_page
    conversation_id, conversation = start_conversation(visitor_client, ui_desk)
    try:
        question = f"hello {unique_suffix()}"
        send_visitor_message(conversation, conversation_id, question)
        poll(
            lambda: conversation.get(f"{PUBLIC_API}/conversations/{conversation_id}/messages").json(),
            lambda messages: any(message["role"] == "assistant" for message in messages),
            timeout=REPLY_TIMEOUT_SECONDS,
            describe=f"the desk's flow to answer in conversation {conversation_id}",
        )

        page.goto(f"/chat-bindings/{ui_desk.binding['id']}")
        bot_section = page.locator('[data-test="conversation-list-section"][data-section="bot"]')
        row = bot_section.get_by_test_id("conversation-row")
        expect(row).to_have_count(1)
        row.click()

        # The flow's reply ("echo: ...") contains the question too, so messages are told apart by role.
        expect(page.locator('[data-test="chat-message"][data-role="user"]')).to_have_count(1)
        expect(page.locator('[data-test="chat-message"][data-role="user"]')).to_contain_text(question)
        expect(page.locator('[data-test="chat-message"][data-role="assistant"]')).to_contain_text(
            ECHO_PREFIX + question
        )

        # A conversation with the bot offers a take over in place of the reply field.
        expect(page.get_by_test_id("chat-reply-input")).to_have_count(0)
        page.get_by_test_id("chat-take-over-button").click()
        reply_field = page.get_by_test_id("chat-reply-input")
        expect(reply_field).to_be_enabled(timeout=ACTION_TIMEOUT_MILLISECONDS)
        held = poll(
            lambda: superadmin_client.get(f"{OPERATOR_API}/conversations/{conversation_id}").json(),
            lambda row_state: row_state["mode"] == "human",
            timeout=ACTION_TIMEOUT_MILLISECONDS / 1000,
            describe=f"conversation {conversation_id} to be taken over",
        )
        assert held["assigned_operator_id"] is not None, held

        answer = f"a person here {unique_suffix()}"
        reply_field.fill(answer)
        page.get_by_test_id("chat-send-button").click()

        operator_messages = poll(
            lambda: [
                message
                for message in conversation.get(f"{PUBLIC_API}/conversations/{conversation_id}/messages").json()
                if message["role"] == "operator"
            ],
            bool,
            timeout=ACTION_TIMEOUT_MILLISECONDS / 1000,
            describe=f"the operator's reply to reach the visitor in {conversation_id}",
        )
        assert [message["content"] for message in operator_messages] == [answer]
        expect(page.locator('[data-test="chat-message"][data-role="operator"]')).to_contain_text(answer)
    finally:
        conversation.close()
