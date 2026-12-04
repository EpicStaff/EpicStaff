"""Tool resources: a member who may manage tools, and an agent for the tool runs.

superadmin_client -> tools_client      (role: the runner role plus full CRUD on `tools`)
tools_client + e2e_llm_config -> tool_agent

The bootstrap user's role (RUNNER_ROLE_PERMISSIONS) has no `tools` permission, and the secrets
API refuses API keys, so the tool tests use a JWT member whose role adds `tools`. Its other
permissions are the runner's, so it can create surfaces, agents and flows, run them, and use the
secrets a tool setting names.
"""

from collections.abc import Iterator

import pytest

from fixtures.accounts import role_jwt_client
from helpers.api import ApiClient
from helpers.bootstrap import FULL_CRUD, RUNNER_ROLE_PERMISSIONS
from helpers.tool_flows import create_tool_agent

TOOLS_ROLE_PERMISSIONS = [
    *RUNNER_ROLE_PERMISSIONS,
    {"resource_type": "tools", "actions": FULL_CRUD},
]


@pytest.fixture(scope="session")
def tools_client(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int) -> Iterator[ApiClient]:
    """A JWT member of the bootstrap organization whose role may manage tools."""
    yield from role_jwt_client(superadmin_client, anonymous_client, org_id, "E2E Tools", TOOLS_ROLE_PERMISSIONS)


@pytest.fixture(scope="session")
def tool_agent(tools_client: ApiClient, e2e_llm_config: dict) -> dict:
    """An agent on the mock LLM config; its tools come from the surfaces a flow attaches."""
    return create_tool_agent(tools_client, e2e_llm_config["id"])
