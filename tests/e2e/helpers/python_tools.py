"""Request bodies for custom python tools and for the surfaces that connect them.

A python tool declares `variables`; each has an `input_type`:
- `agent_input`: an argument the agent fills in (it becomes the tool's JSON schema);
- `user_input`: a setting the surface connection fills in (`settings`), read by the code as a
  module-level global;
- `mixed`: both.
A connection is one row of a surface's `python_tools`; one tool may be connected several times,
each with its own name, description and settings.
"""

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix

# Doubles the number the agent passes; the result is unique to the argument.
# No trailing newline: the API stores code with its trailing whitespace stripped.
ECHO_TOOL_CODE = 'def main(x):\n    return f"echo-{x * 2}"'
ECHO_REPLACEMENT_CODE = 'def main(x):\n    return f"echo-v2-{x * 3}"'
NUMBER_ARGUMENT = {
    "name": "x",
    "type": "number",
    "description": "The number to work on.",
    "input_type": "agent_input",
    "required": True,
}
ECHO_VARIABLES = [NUMBER_ARGUMENT]

# Reads one plain setting and one that may hold a secret marker. The secret itself never
# leaves the sandbox: the tool returns the first characters of its SHA-256 digest.
SETTINGS_TOOL_CODE = """\
import hashlib

from epicstaff_common import resolve_setting


def main(x):
    prefix = resolve_setting(globals(), "prefix")
    token = resolve_setting(globals(), "token")
    digest = hashlib.sha256(token.encode()).hexdigest()[:12]
    return f"{prefix}-{digest}-{x * 2}"
"""
SETTINGS_VARIABLES = [
    NUMBER_ARGUMENT,
    {
        "name": "prefix",
        "type": "string",
        "description": "Text the result starts with.",
        "input_type": "user_input",
        "required": True,
    },
    {
        "name": "token",
        "type": "string",
        "description": "A credential the tool reads; it may hold a secret marker.",
        "input_type": "user_input",
        "required": True,
    },
]


def secret_marker(secret_name: str) -> str:
    """The text that stands for a secret's value in a stored setting."""
    return f"epicstaff_secret({secret_name})"


def python_tool_body(
    *,
    name: str | None = None,
    description: str = "Doubles a number.",
    code: str = ECHO_TOOL_CODE,
    variables: list[dict] | None = None,
    labels: list[int] | None = None,
    entrypoint: str = "main",
    secret_ids: list[int] | None = None,
) -> dict:
    python_code: dict = {"code": code, "entrypoint": entrypoint}
    if secret_ids is not None:
        python_code["secret_ids"] = secret_ids
    body: dict = {
        "name": name or f"e2e-tool-{unique_suffix()}",
        "description": description,
        "variables": ECHO_VARIABLES if variables is None else variables,
        "python_code": python_code,
    }
    if labels is not None:
        body["labels"] = labels
    return body


def create_python_tool(client: ApiClient, **fields: object) -> dict:
    return client.post("/api/python-code-tool/", json=python_tool_body(**fields), expect=201).json()


def connection(
    python_tool_id: int,
    *,
    name: str = "",
    description: str = "",
    settings: dict | None = None,
    mode: str = "allow",
    connection_id: int | None = None,
) -> dict:
    """One entry of a surface's `python_tools`; `connection_id` names a row the surface already has."""
    entry: dict = {
        "python_tool": python_tool_id,
        "mode": mode,
        "name": name,
        "description": description,
        "settings": settings or {},
    }
    if connection_id is not None:
        entry["id"] = connection_id
    return entry


def create_surface(client: ApiClient, *, name: str | None = None, **fields: object) -> dict:
    """`POST /api/surfaces/`; `fields` are `python_tools`, `mcp_tools`, `instructions`, `owner_agent`, `labels`."""
    return client.post(
        "/api/surfaces/",
        json={"name": name or f"e2e-surface-{unique_suffix()}", **fields},
        expect=201,
    ).json()
