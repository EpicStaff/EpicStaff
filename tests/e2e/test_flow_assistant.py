"""Flow Assistant: a per-flow chat whose reply comes from the organization's LLM as structured JSON.

Contract (src/django_app, tables/views/flow_assistant_views.py, tables/services/flow_assistant/):
- `GET/PATCH /api/flow-assistants/<graph>/` is the flow's assistant (created on first read) with an
  optional own `llm_config` and a `system_prompt_preview` built from the flow;
- a conversation belongs to its user: start one (201 `{conversation_id}`), send a message (200
  `{stream_url}`), open the stream: `token` frames (the reply's `message` text), `tool_call` /
  `tool_result` frames when the model asks for one of the assistant's read-only flow tools,
  one `structured` frame (`message`, `ef_tables`, `action_message`, from the model's JSON reply)
  and `done`. The turn is stored in the conversation by then;
- the model is the assistant's own `llm_config`, else the organization's Flow Assistant default
  (`flow_assistant_llm_config`, read on every reply, so changing it applies at once); with
  neither the stream sends an `error` frame (`flow_assistant_llm_config_missing`'s message) and
  calls no model;
- the request to the model carries the assistant's instructions (naming the flow) as the system
  message, the whole conversation so far, and the assistant's tools;
- Flows `read` is enough to use it (by design); another user's conversation is 403 and another
  organization's flow a 404 `not_found`.

The mock LLM (tests/e2e/mock_llm/server.py) recognises the assistant's system prompt and always
answers with one JSON object of the assistant's output schema; `CALL_TOOL <tool>` in the user
message makes it call that tool first.
"""

import json

import pytest

from fixtures.llm import QUICKSTART_API_KEY
from helpers.api import BASE_URL, ApiClient, assert_error, page_results
from helpers.bootstrap import unique_suffix
from helpers.flow_assistant import (
    ASSISTANT_PATH,
    CONVERSATIONS_PATH,
    ask_assistant,
    assistant_calls,
    start_conversation,
)
from helpers.flows import CreatedFlow, create_python_flow
from helpers.llm_flows import calls_for_model
from helpers.mock_llm import MockLlmClient
from helpers.redaction import Secret

DEFAULT_MODELS_PATH = "/api/default-models/"
MOCK_LLM_BASE_URL_IN_STACK = "http://mock-llm:8080/v1"
REPLY_PREFIX = "FLOW ASSISTANT: "
TOOL_ANSWER_PREFIX = "ANSWER: "
EXPECTED_TABLE_ID = "e2e_assistant_table"
EXPECTED_ACTION_TEXT = "Tell me more"
ASSISTANT_TOOL = "get_flow_overview"


def expected_tables(user_message: str) -> list[dict]:
    return [
        {
            "id": EXPECTED_TABLE_ID,
            "columns": [{"key": "topic", "title": "Topic", "type": "text"}],
            "rows": [{"topic": user_message}],
        }
    ]


def expected_actions() -> list[dict]:
    return [{"type": "prompt", "action": "sendAction", "text": EXPECTED_ACTION_TEXT}]


def create_mock_llm_config(client: ApiClient, provider_id: int, secret_id: int) -> dict:
    """An LLM config of the client's organization that calls mock-llm; its model name is unique."""
    model = client.post(
        "/api/llm-models/", json={"name": f"mock-gpt-{unique_suffix()}", "llm_provider": provider_id}, expect=201
    ).json()
    config = client.post(
        "/api/llm-configs/",
        json={
            "custom_name": f"e2e-assistant-llm-{unique_suffix()}",
            "model": model["id"],
            "api_key_secret_id": secret_id,
            "parameters": {"temperature": 0, "max_tokens": 1000},
            "connection": {"base_url": MOCK_LLM_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()
    return {"id": config["id"], "model_name": model["name"]}


class FreshOrg:
    """A new organization with a flow, two mock LLM configs and no default models."""

    def __init__(self, client: ApiClient, flow: CreatedFlow, configs: list[dict]) -> None:
        self.client = client
        self.flow = flow
        self.first_config, self.second_config = configs

    def set_default_assistant_llm(self, config: dict | None) -> None:
        body = {"flow_assistant_llm_config": None if config is None else config["id"]}
        self.client.put(DEFAULT_MODELS_PATH, json=body)


@pytest.fixture
def fresh_org(superadmin_client: ApiClient, superadmin_access_token: Secret) -> FreshOrg:
    organization = superadmin_client.post(
        "/api/admin/organizations/", json={"name": f"e2e-assistant-org-{unique_suffix()}"}, expect=201
    ).json()
    client = ApiClient.with_jwt(BASE_URL, superadmin_access_token, organization["id"])
    try:
        [provider] = page_results(client.get("/api/providers/", params={"name": "openai"}).json())
        secret = client.post(
            "/api/secrets/",
            json={"name": f"e2e_secret_{unique_suffix()}", "value": QUICKSTART_API_KEY},
            expect=201,
        ).json()
        configs = [create_mock_llm_config(client, provider["id"], secret["id"]) for _ in range(2)]
        flow = create_python_flow(client, f"e2e-assistant-fresh-{unique_suffix()}")
        yield FreshOrg(client, flow, configs)
    finally:
        client.close()


@pytest.fixture(scope="module")
def assistant_flow(user_client: ApiClient) -> CreatedFlow:
    return create_python_flow(user_client, f"e2e-assistant-{unique_suffix()}")


@pytest.fixture(scope="module")
def assistant_with_own_llm(user_client: ApiClient, assistant_flow: CreatedFlow, e2e_llm_config: dict) -> dict:
    return user_client.patch(
        ASSISTANT_PATH.format(graph_id=assistant_flow.graph_id), json={"llm_config": e2e_llm_config["id"]}
    ).json()


# The assistant's settings


def test_the_assistant_is_created_on_first_read_with_a_prompt_preview(user_client: ApiClient) -> None:
    flow = create_python_flow(user_client, f"e2e-assistant-settings-{unique_suffix()}")
    body = user_client.get(ASSISTANT_PATH.format(graph_id=flow.graph_id)).json()
    assert isinstance(body["id"], int)
    assert body["llm_config"] is None
    assert f"'{flow.created['name']}'" in body["system_prompt_preview"]


def test_the_own_llm_config_is_set_and_cleared(
    user_client: ApiClient, assistant_flow: CreatedFlow, e2e_llm_config: dict, assistant_with_own_llm: dict
) -> None:
    path = ASSISTANT_PATH.format(graph_id=assistant_flow.graph_id)
    assert assistant_with_own_llm["llm_config"] == e2e_llm_config["id"]
    assert user_client.get(path).json()["llm_config"] == e2e_llm_config["id"]
    # Cleared on a separate flow's assistant, so the module's own config stays for the replies.
    other = create_python_flow(user_client, f"e2e-assistant-clear-{unique_suffix()}")
    other_path = ASSISTANT_PATH.format(graph_id=other.graph_id)
    user_client.patch(other_path, json={"llm_config": e2e_llm_config["id"]})
    assert user_client.patch(other_path, json={"llm_config": None}).json()["llm_config"] is None


def test_an_llm_config_of_another_organization_is_refused(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, assistant_flow: CreatedFlow
) -> None:
    foreign_config = other_org_superadmin_client.post(
        "/api/llm-configs/",
        json={"custom_name": f"e2e-foreign-llm-{unique_suffix()}", "provider": "openai", "model_name": "gpt-4o"},
        expect=201,
    ).json()
    response = user_client.patch(
        ASSISTANT_PATH.format(graph_id=assistant_flow.graph_id),
        json={"llm_config": foreign_config["id"]},
        expect=None,
    )
    # Refused like a missing id: another organization's config is never revealed.
    assert assert_error(response, 400, "does_not_exist")["attr"] == "llm_config"


# A reply on the assistant's own LLM config


def test_reply_is_the_models_structured_answer_and_is_stored(
    user_client: ApiClient,
    mock_llm: MockLlmClient,
    mock_llm_model: dict,
    assistant_flow: CreatedFlow,
    assistant_with_own_llm: dict,
) -> None:
    graph_id = assistant_flow.graph_id
    user_message = "What do you do?"
    marker = mock_llm.marker()

    turn = ask_assistant(user_client, graph_id, user_message)

    assert turn.names_without_tokens == ["structured", "done"], turn.events
    answer = f"{REPLY_PREFIX}{user_message}"
    assert turn.structured["message"] == answer
    assert turn.structured["ef_tables"] == expected_tables(user_message)
    assert turn.structured["action_message"] == expected_actions()
    assert turn.token_text == answer

    [call] = assistant_calls(mock_llm, marker, assistant_flow.created["name"])
    assert calls_for_model([call], mock_llm_model["name"]) == [call]
    assert call["body"]["stream"] is True
    messages = call["body"]["messages"]
    assert [message["role"] for message in messages] == ["system", "user"]
    assert messages[1]["content"] == user_message
    offered = {tool["function"]["name"] for tool in call["body"]["tools"]}
    assert ASSISTANT_TOOL in offered

    conversation = user_client.get(
        f"{CONVERSATIONS_PATH.format(graph_id=graph_id)}{turn.conversation_id}/"
    ).json()
    assert [message["role"] for message in conversation["messages"]] == ["system", "user", "assistant"]
    stored = conversation["messages"][2]
    assert stored["content"] == answer
    assert stored["ef_tables"] == expected_tables(user_message)
    assert stored["action_message"] == expected_actions()
    assert conversation["title"] == user_message
    [listed] = [
        row
        for row in page_results(user_client.get(CONVERSATIONS_PATH.format(graph_id=graph_id)).json())
        if row["id"] == turn.conversation_id
    ]
    assert listed["message_count"] == 3


def test_the_next_message_sends_the_conversation_so_far(
    user_client: ApiClient, mock_llm: MockLlmClient, assistant_flow: CreatedFlow, assistant_with_own_llm: dict
) -> None:
    graph_id = assistant_flow.graph_id
    first = ask_assistant(user_client, graph_id, "First question")
    marker = mock_llm.marker()

    second = ask_assistant(user_client, graph_id, "Second question", conversation_id=first.conversation_id)

    assert second.structured["message"] == f"{REPLY_PREFIX}Second question"
    [call] = assistant_calls(mock_llm, marker, assistant_flow.created["name"])
    messages = call["body"]["messages"]
    assert [message["role"] for message in messages] == ["system", "user", "assistant", "user"]
    assert messages[2]["content"] == first.structured["message"]
    assert messages[3]["content"] == "Second question"


def test_the_assistant_runs_a_flow_tool_and_answers_from_its_result(
    user_client: ApiClient, mock_llm: MockLlmClient, assistant_flow: CreatedFlow, assistant_with_own_llm: dict
) -> None:
    flow_name = assistant_flow.created["name"]
    marker = mock_llm.marker()

    turn = ask_assistant(user_client, assistant_flow.graph_id, f"CALL_TOOL {ASSISTANT_TOOL} What is in this flow?")

    assert turn.names_without_tokens == ["tool_call", "tool_result", "structured", "done"], turn.events
    [tool_call] = turn.of_type("tool_call")
    assert tool_call.data["name"] == ASSISTANT_TOOL
    assert tool_call.data["arguments"] == {}
    [tool_result] = turn.of_type("tool_result")
    assert tool_result.data["id"] == tool_call.data["id"]
    overview = json.loads(tool_result.data["content"])
    assert overview["id"] == assistant_flow.graph_id
    assert overview["name"] == flow_name
    answer = turn.structured["message"]
    assert answer.startswith(TOOL_ANSWER_PREFIX)
    assert flow_name in answer

    calls = assistant_calls(mock_llm, marker, flow_name)
    assert len(calls) == 2
    assert calls[1]["body"]["messages"][-1]["role"] == "tool"


# Which LLM answers


def test_a_reply_uses_the_organizations_flow_assistant_default_llm(
    fresh_org: FreshOrg, mock_llm: MockLlmClient
) -> None:
    client, flow = fresh_org.client, fresh_org.flow
    flow_name = flow.created["name"]
    first, second = fresh_org.first_config, fresh_org.second_config
    assert client.get(ASSISTANT_PATH.format(graph_id=flow.graph_id)).json()["llm_config"] is None

    def model_used_for(message: str, **ask_arguments: object) -> str:
        marker = mock_llm.marker()
        turn = ask_assistant(client, flow.graph_id, message, **ask_arguments)
        assert turn.names_without_tokens == ["structured", "done"], turn.events
        [call] = assistant_calls(mock_llm, marker, flow_name)
        return call["body"]["model"]

    fresh_org.set_default_assistant_llm(first)
    assert model_used_for("Which model is this?").endswith(first["model_name"])

    # Read on every reply: changing the default applies without touching the assistant.
    fresh_org.set_default_assistant_llm(second)
    assert model_used_for("And now?").endswith(second["model_name"])

    # The assistant's own config wins over the default.
    client.patch(ASSISTANT_PATH.format(graph_id=flow.graph_id), json={"llm_config": first["id"]})
    assert model_used_for("And with its own?").endswith(first["model_name"])


def test_with_no_llm_configured_the_stream_reports_it_and_calls_no_model(
    fresh_org: FreshOrg, mock_llm: MockLlmClient
) -> None:
    flow = fresh_org.flow
    marker = mock_llm.marker()

    turn = ask_assistant(fresh_org.client, flow.graph_id, "Is anyone there?")

    assert turn.names_without_tokens == ["error"], turn.events
    assert "No LLM is set for the Flow Assistant" in turn.of_type("error")[0].data["detail"]
    assert assistant_calls(mock_llm, marker, flow.created["name"]) == []


# Conversations and access


def test_a_deleted_conversation_is_gone(user_client: ApiClient, assistant_flow: CreatedFlow) -> None:
    graph_id = assistant_flow.graph_id
    conversation_id = start_conversation(user_client, graph_id)
    conversation_path = f"{CONVERSATIONS_PATH.format(graph_id=graph_id)}{conversation_id}/"

    user_client.delete(conversation_path, expect=204)

    assert_error(user_client.get(conversation_path, expect=None), 404, "not_found")
    listed = page_results(user_client.get(CONVERSATIONS_PATH.format(graph_id=graph_id)).json())
    assert conversation_id not in [row["id"] for row in listed]


def test_a_read_only_member_can_chat_but_not_in_anothers_conversation(
    user_client: ApiClient, viewer_client: ApiClient, assistant_flow: CreatedFlow
) -> None:
    graph_id = assistant_flow.graph_id
    owners_conversation = start_conversation(user_client, graph_id)
    # By design Flows `read` is enough to start a conversation of one's own...
    assert start_conversation(viewer_client, graph_id) != owners_conversation
    # ...but it is private to its user.
    response = viewer_client.get(
        f"{CONVERSATIONS_PATH.format(graph_id=graph_id)}{owners_conversation}/", expect=None
    )
    assert_error(response, 403, "permission_denied")


def test_other_organization_cannot_use_the_assistant(
    user_client: ApiClient, other_org_superadmin_client: ApiClient, assistant_flow: CreatedFlow
) -> None:
    graph_id = assistant_flow.graph_id
    conversation_id = start_conversation(user_client, graph_id)
    conversations = CONVERSATIONS_PATH.format(graph_id=graph_id)
    foreign = other_org_superadmin_client
    assert_error(foreign.get(ASSISTANT_PATH.format(graph_id=graph_id), expect=None), 404, "not_found")
    assert_error(foreign.post(conversations, json={}, expect=None), 404, "not_found")
    assert_error(foreign.get(f"{conversations}{conversation_id}/", expect=None), 404, "not_found")
    sent = foreign.post(f"{conversations}{conversation_id}/messages/", json={"message": "hi"}, expect=None)
    assert_error(sent, 404, "not_found")
