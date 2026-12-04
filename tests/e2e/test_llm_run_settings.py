"""What an LLM config's extra headers and token prices do to a run.

One config carries both settings and one Start -> Task -> End flow runs on it against mock-llm
(helpers/llm_flows.py: a single chat completion):

- `extra_headers` are sent with the LLM request: the mock's call log records the request
  headers (credentials are redacted there), so the unique probe header shows up in it.
- `input_cost_per_token` / `output_cost_per_token` replace litellm's price map: the session's
  `total_token_usage.total_cost_usd` is the prompt tokens times the input price plus the
  completion tokens times the output price, for the token counts the mock reported. The model
  is a unique custom name litellm has no price for, so a non-zero cost can only come from the
  config's own prices.

The config is created without either setting and updated afterwards, so the update path is
covered by the same run.
"""

import uuid

import pytest

from fixtures.llm import MOCK_LLM_BASE_URL_IN_STACK, Quickstart
from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.llm_flows import calls_for_model, run_llm_task_flow
from helpers.mock_llm import CHAT_COMPLETIONS_PATH, MockLlmClient

PROBE_HEADER = "X-E2E-Probe"
INPUT_COST_PER_TOKEN = 0.00002
OUTPUT_COST_PER_TOKEN = 0.00005
REDACTED_HEADER_VALUE = "<redacted>"


@pytest.fixture(scope="module")
def probe_value() -> str:
    return f"probe-{uuid.uuid4()}"


@pytest.fixture(scope="module")
def model_name() -> str:
    return f"e2e-priced-{unique_suffix()}"


@pytest.fixture(scope="module")
def configured_llm(
    user_client: ApiClient, quickstart: Quickstart, model_name: str, probe_value: str
) -> dict:
    """The config after its update: headers and prices set by a PATCH of a plain config."""
    created = user_client.post(
        "/api/llm-configs/",
        json={
            "custom_name": f"e2e-run-settings-{unique_suffix()}",
            "provider": "openai",
            "model_name": model_name,
            "api_key_secret_id": quickstart.secret_id,
            "connection": {"base_url": MOCK_LLM_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()
    assert created["extra_headers"] == {}
    assert created["input_cost_per_token"] is None
    return user_client.patch(
        f"/api/llm-configs/{created['id']}/",
        json={
            "extra_headers": {PROBE_HEADER: probe_value},
            "input_cost_per_token": INPUT_COST_PER_TOKEN,
            "output_cost_per_token": OUTPUT_COST_PER_TOKEN,
        },
    ).json()


@pytest.fixture(scope="module")
def run_session(user_client: ApiClient, configured_llm: dict) -> dict:
    return run_llm_task_flow(user_client, configured_llm["id"])


@pytest.fixture(scope="module")
def llm_calls(run_session: dict, mock_llm: MockLlmClient, model_name: str) -> list[dict]:
    chat_calls = [call for call in mock_llm.calls() if call["path"] == CHAT_COMPLETIONS_PATH]
    return calls_for_model(chat_calls, model_name)


def test_update_stores_extra_headers_and_prices(
    user_client: ApiClient, configured_llm: dict, probe_value: str
) -> None:
    stored = user_client.get(f"/api/llm-configs/{configured_llm['id']}/").json()
    assert stored["extra_headers"] == {PROBE_HEADER: probe_value}
    assert stored["input_cost_per_token"] == INPUT_COST_PER_TOKEN
    assert stored["output_cost_per_token"] == OUTPUT_COST_PER_TOKEN


def test_extra_header_is_sent_to_the_llm(llm_calls: list[dict], probe_value: str) -> None:
    assert llm_calls, "mock-llm saw no chat completion for this config's model"
    assert all(call["headers"].get(PROBE_HEADER.lower()) == probe_value for call in llm_calls)


def test_mock_llm_log_never_holds_the_credentials(llm_calls: list[dict]) -> None:
    assert llm_calls
    for call in llm_calls:
        assert call["headers"]["authorization"] == REDACTED_HEADER_VALUE
        assert len(call["authorization_fingerprint"]) == 12


def test_session_cost_is_the_tokens_times_the_config_prices(run_session: dict) -> None:
    usage = run_session["status_data"]["total_token_usage"]
    assert usage["prompt_tokens"] > 0
    assert usage["completion_tokens"] > 0
    expected = usage["prompt_tokens"] * INPUT_COST_PER_TOKEN + usage["completion_tokens"] * OUTPUT_COST_PER_TOKEN
    assert usage["total_cost_usd"] == pytest.approx(expected, rel=1e-6), usage
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]
