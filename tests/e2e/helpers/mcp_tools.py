"""Request bodies for MCP tool configs that point at the stub MCP server of mock-llm."""

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix

MCP_TOOLS_PATH = "/api/mcp-tools/"
MOCK_MCP_URL_IN_STACK = "http://mock-llm:8080/mcp"
# The one tool the stub server offers (mock_llm/server.py).
MCP_TOOL_NAME = "e2e_echo"


def mcp_tool_body(**fields: object) -> dict:
    """A config for the stub server; the query string keeps the agent's description cache per tool."""
    suffix = unique_suffix()
    return {
        "name": f"e2e-mcp-{suffix}",
        "transport": f"{MOCK_MCP_URL_IN_STACK}?e2e={suffix}",
        "tool_name": MCP_TOOL_NAME,
        "timeout": 30,
        "init_timeout": 10,
        **fields,
    }


def create_mcp_tool(client: ApiClient, **fields: object) -> dict:
    return client.post(MCP_TOOLS_PATH, json=mcp_tool_body(**fields), expect=201).json()
