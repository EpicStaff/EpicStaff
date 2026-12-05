"""Resources for the flow-control node tests: an LLM config that cannot connect, key-value tables.

mock_llm_model + quickstart -> unreachable_llm_config
superadmin_client           -> key_value_table (one fresh table per test)

The test user's role holds no `key_value_tables` permission, so tables, and the flows whose
key-value nodes use them, are created with the superadmin client (a Key-Value node save needs
the table permissions of its mode).
"""

from collections.abc import Callable

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from fixtures.llm import Quickstart

# Port 9 (discard) on the loopback of the crew container: nothing listens there, so the call
# is refused at once, which LiteLLM reports as an API connection error (a fallback trigger).
UNREACHABLE_BASE_URL_IN_STACK = "http://127.0.0.1:9/v1"


@pytest.fixture(scope="session")
def unreachable_llm_config(user_client: ApiClient, mock_llm_model: dict, quickstart: Quickstart) -> dict:
    """An LLM config on the mock model whose base URL refuses every connection."""
    return user_client.post(
        "/api/llm-configs/",
        json={
            "custom_name": f"e2e-unreachable-llm-{unique_suffix()}",
            "model": mock_llm_model["id"],
            "api_key_secret_id": quickstart.secret_id,
            "parameters": {"temperature": 0, "max_tokens": 1000},
            "connection": {"base_url": UNREACHABLE_BASE_URL_IN_STACK},
        },
        expect=201,
    ).json()


@pytest.fixture
def key_value_table(superadmin_client: ApiClient) -> Callable[[], dict]:
    """Factory: create an empty key-value table with a unique name."""

    def create() -> dict:
        return superadmin_client.post(
            "/api/key-value-tables/", json={"name": f"e2e-table-{unique_suffix()}"}, expect=201
        ).json()

    return create
