"""Classification decision table end to end: the LLM classifies a ticket and the table routes on it.

Start -> Classification table -> (`e2e_route_billing` | `e2e_route_technical` | `e2e_route_other`) -> End.
Row 0 asks the LLM (a prompt the mock LLM recognises, see mock_llm/server.py rule 0b) and maps the
answer's `category` to `variables.category`; the rows after it route on that variable, and `other`
is the table's default route. The mock labels a ticket from its keywords, so the ticket text
chosen per run decides the route. Every ticket carries a unique token: the mock's call log is
shared by the whole suite, and a token tells this run's requests from the others.

The fallback test points the prompt's config at a base URL that refuses connections and the
node's fallback config at the mock: the primary call fails with a connection error, which is one
of the errors that move a call to the fallback config, and the fallback answers once.
"""

import functools

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.control_flows import (
    CLASSIFICATION_PROMPT_KEY,
    CLASSIFICATION_TABLE_NAME,
    FinishedRun,
    classification_table_save_payload,
    executed_python_node_names,
    messages_of_type,
    run_flow_to_end,
    runtime_names,
)
from helpers.flows import CreatedFlow, create_flow
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient

BILLING_TICKET = "I was charged twice, please refund my invoice."
TECHNICAL_TICKET = "The app shows an error and a crash on start."
OTHER_TICKET = "Hello, just saying thanks for the nice service."


def create_table_flow(
    client: ApiClient, prompt_config: dict, fallback_config: dict | None = None
) -> CreatedFlow:
    return create_flow(
        client,
        f"e2e-classification-{unique_suffix()}",
        functools.partial(
            classification_table_save_payload,
            prompt_llm_config_id=prompt_config["id"],
            fallback_llm_config_id=None if fallback_config is None else fallback_config["id"],
        ),
    )


@pytest.fixture(scope="module")
def classification_flow(user_client: ApiClient, e2e_llm_config: dict) -> CreatedFlow:
    return create_table_flow(user_client, e2e_llm_config)


def run_with_ticket(client: ApiClient, flow: CreatedFlow, ticket: str) -> tuple[FinishedRun, str]:
    """Run the flow on `ticket` made unique by a token; return the run and the full ticket text."""
    unique_ticket = f"{ticket} ref-{unique_suffix()}"
    return run_flow_to_end(client, flow.graph_id, {"ticket": unique_ticket}), unique_ticket


def assert_routed_to(flow: CreatedFlow, run: FinishedRun, branch: str) -> None:
    python_names = runtime_names(flow, "python_node_list")
    table_name = runtime_names(flow, "classification_decision_table_node_list")[CLASSIFICATION_TABLE_NAME]
    assert executed_python_node_names(run.messages) == {python_names[branch]}
    assert run.final_variables["route"] == branch
    [finish] = messages_of_type(run.messages, "finish", table_name)
    assert finish["message_data"]["output"] == python_names[branch]


def prompt_message(flow: CreatedFlow, run: FinishedRun) -> dict:
    table_name = runtime_names(flow, "classification_decision_table_node_list")[CLASSIFICATION_TABLE_NAME]
    [message] = messages_of_type(run.messages, "classification_prompt", table_name)
    return message["message_data"]


def mock_calls_carrying(mock_llm: MockLlmClient, marker: int, token: str) -> list[dict]:
    """Chat completion requests since `marker` whose body holds `token`."""
    return [call for call in mock_llm.calls_since(marker, CHAT_COMPLETIONS_PATH) if token in str(call["body"])]


@pytest.mark.parametrize(
    ("ticket", "category"),
    [(BILLING_TICKET, "billing"), (TECHNICAL_TICKET, "technical"), (OTHER_TICKET, "other")],
    ids=["billing", "technical", "other"],
)
def test_route_follows_the_llm_classification(
    user_client: ApiClient,
    classification_flow: CreatedFlow,
    e2e_llm_config: dict,
    mock_llm: MockLlmClient,
    ticket: str,
    category: str,
) -> None:
    marker = mock_llm.marker()

    run, unique_ticket = run_with_ticket(user_client, classification_flow, ticket)

    assert_routed_to(classification_flow, run, f"e2e_route_{category}")
    assert run.final_variables["category"] == category
    assert run.final_variables["classification"] == {"category": category}
    prompt = prompt_message(classification_flow, run)
    assert prompt["prompt_id"] == CLASSIFICATION_PROMPT_KEY
    assert unique_ticket in prompt["prompt_text"]
    assert prompt["parsed_result"] == {"category": category}
    assert prompt["llm_config"]["id"] == e2e_llm_config["id"]
    assert prompt["fallback"] is None
    assert len(mock_calls_carrying(mock_llm, marker, unique_ticket)) == 1


def test_fallback_config_answers_when_the_primary_cannot_connect(
    user_client: ApiClient,
    e2e_llm_config: dict,
    unreachable_llm_config: dict,
    mock_llm: MockLlmClient,
) -> None:
    flow = create_table_flow(user_client, unreachable_llm_config, fallback_config=e2e_llm_config)
    marker = mock_llm.marker()

    run, unique_ticket = run_with_ticket(user_client, flow, BILLING_TICKET)

    assert_routed_to(flow, run, "e2e_route_billing")
    prompt = prompt_message(flow, run)
    assert prompt["parsed_result"] == {"category": "billing"}
    assert prompt["llm_config"]["id"] == e2e_llm_config["id"]
    assert prompt["fallback"]["primary"]["id"] == unreachable_llm_config["id"]
    assert prompt["fallback"]["error_type"]
    # The primary never reached the mock, so the one request it holds is the fallback's.
    assert len(mock_calls_carrying(mock_llm, marker, unique_ticket)) == 1
