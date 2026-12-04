"""One table of the RBAC resource types that have a CRUD API, for the permission matrix tests.

Each row names the resource type, a list endpoint and a minimal create request. The tests
grant a role `read` (or `read`, `create`, `update`) on every row and check what the API does.
Secrets are reachable only with a login (an API key is refused there), so the matrix tests use
JWT clients.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from helpers.bootstrap import unique_suffix
from helpers.redaction import register_secret

AGENT_INSTRUCTION = "e2e matrix agent"
PYTHON_TOOL_CODE = "def main():\n    return {}\n"
FLOW_TIME_TO_LIVE_SECONDS = 600


@dataclass(frozen=True)
class MatrixResource:
    resource_type: str
    list_path: str
    create_path: str
    # Takes the id of an LLM model the organization can use.
    build_create_payload: Callable[[int], dict]


def _name(prefix: str) -> str:
    return f"e2e-matrix-{prefix}-{unique_suffix()}"


MATRIX_RESOURCES: list[MatrixResource] = [
    MatrixResource(
        "agents",
        "/api/agent-definitions/",
        "/api/agent-definitions/",
        lambda model_id: {
            "name": _name("agent"),
            "instruction_list": [{"name": "main", "content": AGENT_INSTRUCTION}],
        },
    ),
    MatrixResource(
        "tools",
        "/api/python-code-tool/",
        "/api/python-code-tool/",
        lambda model_id: {
            "name": _name("tool"),
            "description": "Created by the e2e permission matrix.",
            "variables": [],
            "python_code": {"code": PYTHON_TOOL_CODE, "entrypoint": "main"},
        },
    ),
    MatrixResource(
        "knowledge_sources",
        "/api/source-collections/",
        "/api/source-collections/",
        lambda model_id: {"collection_name": _name("collection")},
    ),
    MatrixResource(
        "files",
        "/api/storage/list/",
        "/api/storage/mkdir/",
        lambda model_id: {"path": _name("folder")},
    ),
    MatrixResource(
        "llm_configs",
        "/api/llm-configs/",
        "/api/llm-configs/",
        lambda model_id: {"custom_name": _name("llm"), "model": model_id},
    ),
    MatrixResource(
        "secrets",
        "/api/secrets/",
        "/api/secrets/",
        lambda model_id: {"name": _name("secret"), "value": register_secret(f"matrix-{uuid.uuid4()}")},
    ),
    MatrixResource(
        "flows",
        "/api/graphs/",
        "/api/graphs/",
        lambda model_id: {"name": _name("flow"), "time_to_live": FLOW_TIME_TO_LIVE_SECONDS},
    ),
    MatrixResource(
        "surfaces",
        "/api/surfaces/",
        "/api/surfaces/",
        lambda model_id: {"name": _name("surface")},
    ),
    MatrixResource(
        "key_value_tables",
        "/api/key-value-tables/",
        "/api/key-value-tables/",
        lambda model_id: {"name": _name("table")},
    ),
]

READ_ONLY_PERMISSIONS = [
    {"resource_type": resource.resource_type, "actions": ["read"]} for resource in MATRIX_RESOURCES
]
# `update` is what saving a flow and changing an LLM config need; it never includes `use`.
BUILDER_PERMISSIONS = [
    {"resource_type": resource.resource_type, "actions": ["read", "create", "update"]}
    for resource in MATRIX_RESOURCES
]
