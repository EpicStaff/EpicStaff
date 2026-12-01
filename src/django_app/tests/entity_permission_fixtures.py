"""Shared helpers for the per-item permission tests: stored items of every kind, roles, clients.

Star-imported by the test modules next to `tests.rbac_cross_org_fixtures`, whose
`client_as` and `admin_acme` the fixtures here build on.
"""

import pytest
from agents.models import AgentDefinition
from django.db.models import F
from rest_framework.test import APIClient

from rbac.access.entity_permissions.registry import kind_for_model
from rbac.models import Role, RolePermission
from tables.models import (
    Graph,
    McpTool,
    PythonCode,
    PythonCodeTool,
    Secret,
    SourceCollection,
    StorageFile,
)
from tables.services.storage_service.db_sync import StorageFileSync

# Only these reach a module that star-imports this one.
__all__ = [
    "ITEM_FACTORIES",
    "admin_client",
    "assert_use_denied",
    "client_of",
    "give_rule",
    "make_python_tool",
    "make_role",
    "store",
]


def make_role(org, name, auto_grant_off=(), **default_actions):
    """Store a custom role with these Default Actions and the computed mask in step with them.

    `auto_grant_off` names the resource types whose new-items setting is off.
    """
    role = Role.objects.create(name=name, org=org, is_built_in=False)
    for resource_type, mask in default_actions.items():
        RolePermission.objects.create(
            role=role,
            resource_type=resource_type,
            permissions=mask,
            allowed_permissions=mask,
            auto_grant_new_entities=resource_type not in auto_grant_off,
        )
    return role


def give_rule(role, item, actions):
    """Store the role's own rule on the item and widen the computed mask, as saving a role does."""
    kind = kind_for_model(type(item))
    kind.rule_model.objects.create(role=role, **{kind.link_field: item}, permissions=int(actions))
    RolePermission.objects.filter(role=role, resource_type=kind.resource_type.value).update(
        allowed_permissions=F("allowed_permissions").bitor(int(actions))
    )


def assert_use_denied(response, *secrets):
    """The write was refused once, naming exactly these secrets: ones the caller may view and lacks Use on."""
    assert response.status_code == 403, response.content
    assert response.json()["denied_entities"] == [
        {"entity_type": "secret", "id": secret.id, "name": secret.name, "action": "use"}
        for secret in secrets
    ]


def client_of(user, org):
    """Return a client of `user` acting in `org`, for code that cannot take a fixture."""
    client = APIClient()
    client.force_authenticate(user=user)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(org.id))
    return client


@pytest.fixture
def admin_client(client_as, admin_acme):
    """A client of the built-in Org Admin of Acme."""
    return client_as(admin_acme)


def store(org, *paths):
    """Put files and folders (paths ending with "/") into storage the way an upload does."""
    StorageFileSync.on_bulk_upload(
        org.id,
        files=[(path, 1) for path in paths if not path.endswith("/")],
        folders=[path for path in paths if path.endswith("/")],
    )
    return [StorageFile.objects.get(org=org, path=path) for path in paths]


def make_python_tool(name, **fields):
    code = PythonCode.objects.create(
        code="def main(): return 1", entrypoint="main", global_kwargs={}
    )
    return PythonCodeTool.objects.create(name=name, description="", python_code=code, **fields)


# One minimal stored item per kind, by the kind's code; a new kind fails the tests that
# go over the registry until it gets its line.
ITEM_FACTORIES = {
    "flow": lambda org, name: Graph.objects.create(name=name, org=org),
    "agent": lambda org, name: AgentDefinition.objects.create(name=name, org=org),
    "python_tool": lambda org, name: make_python_tool(name, org=org),
    "mcp_tool": lambda org, name: McpTool.objects.create(
        name=name, org=org, transport="https://example.com/mcp", tool_name="search"
    ),
    "knowledge_source": lambda org, name: SourceCollection.objects.create(
        collection_name=name, org=org
    ),
    "secret": lambda org, name: Secret.objects.create(name=name, value="ciphertext", org=org),
    "file": lambda org, name: store(org, name)[0],
}
