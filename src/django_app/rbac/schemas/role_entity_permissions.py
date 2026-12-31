"""OpenAPI schemas for the role editor's item lists (/api/admin/roles/{id}/entity-permissions/,
and /api/admin/roles/entity-permissions/ for a role being created).

Like every role-admin endpoint they do NOT use the X-Organization-Id header: a custom
role is read in its own organization, a built-in role and a role being created in
`?org_id=`.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from rbac.schemas.admin_surface import admin_read_forbidden_403
from rbac.serializers.entity_permissions import (
    RoleEntityPermissionListSerializer,
    RoleFileEntityPermissionListSerializer,
)

_ORG_ID = OpenApiParameter(
    name="org_id",
    location=OpenApiParameter.QUERY,
    type=OpenApiTypes.INT,
    required=False,
    description=(
        "Required for a built-in role, which belongs to no organization: the organization "
        "whose items are listed. Ignored for a custom role."
    ),
)

_ROWS_DESCRIPTION = (
    "Only items the caller can view are listed, never items in the recycle bin or shared "
    "built-in items. `actions` and `source` describe the role in the URL; `source` is own "
    "only when the item's permissions differ, by value, from what it inherits. "
    "`editable_actions` are the permissions the caller may turn on in an own rule of the "
    "item (their own permissions on it; empty for a built-in role). `own_rule_summary` counts the "
    "items that differ over every item of the kind the caller can view, whatever the "
    "search; a list of flat items carries it on its first page only (null on later pages), "
    "the file tree always."
)

_FORBIDDEN_403 = admin_read_forbidden_403("Caller holds ROLES read in no organization.")

_NOT_FOUND_404 = OpenApiResponse(
    description=(
        "Role not found, a custom role the caller cannot read (role_not_found), or a "
        "built-in role read in an organization that does not exist or where the caller "
        "cannot read roles (organization_not_found) — no existence leak."
    )
)

ROLE_ENTITY_PERMISSIONS_LIST_GET = {
    "summary": "Items of one kind with a role's permissions on each",
    "description": f"Paginated by name; ?search= narrows by name. {_ROWS_DESCRIPTION}",
    "parameters": [
        OpenApiParameter(
            name="entity_kind",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=True,
            enum=["flow", "agent", "python_tool", "mcp_tool", "knowledge_source", "secret"],
            description="The kind of item. Files: use entity-permissions/files/.",
        ),
        OpenApiParameter(
            name="search",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description="Case-insensitive part of the item's name.",
        ),
        OpenApiParameter(
            name="page", location=OpenApiParameter.QUERY, type=OpenApiTypes.INT, required=False
        ),
        OpenApiParameter(
            name="page_size",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.INT,
            required=False,
            description="Items per page (default 50, max 200).",
        ),
        _ORG_ID,
    ],
    "responses": {
        200: RoleEntityPermissionListSerializer,
        400: OpenApiResponse(
            description="Unknown or missing entity_kind, file (listed by the files endpoint), "
            "or a built-in role without org_id (invalid, with `errors`)."
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _FORBIDDEN_403,
        404: _NOT_FOUND_404,
    },
    "examples": [
        OpenApiExample(
            "Flows of a custom role",
            value={
                "count": 2,
                "next": None,
                "previous": None,
                "results": [
                    {
                        "entity_id": 12,
                        "name": "Billing bot",
                        "actions": ["read", "export"],
                        "source": "default_actions",
                        "editable_actions": ["read", "update"],
                    },
                    {
                        "entity_id": 15,
                        "name": "Refund bot",
                        "actions": ["read", "update"],
                        "source": "own",
                        "editable_actions": ["read", "update", "delete"],
                    },
                ],
                "own_rule_summary": {
                    "rules": 1,
                    "rules_with_action": {"read": 1, "update": 1},
                    "rules_without_action": {"delete": 1, "export": 1, "use": 1},
                    "has_items_without_rule": True,
                },
            },
            response_only=True,
        )
    ],
}

ROLE_FILE_ENTITY_PERMISSIONS_GET = {
    "summary": "One folder of the file tree, or a search of it, with a role's permissions",
    "description": (
        "The files and folders directly in ?parent_path=, folders first. With ?search=, the "
        "first 50 items by path whose name holds the text, ignoring case, anywhere in the "
        "organization's tree, each with every folder above it the caller can view, once; "
        "`more_matches` tells that more matched. A file or folder whose permissions do not "
        "differ from what it inherits takes the rule of the nearest folder above it that has "
        f"one (`source` inherited, `inherited_from` that folder). {_ROWS_DESCRIPTION} "
        "For files `own_rule_summary.has_items_without_rule` speaks of top-level items; an "
        "item inside a folder follows that folder. Create is held by folders only."
    ),
    "parameters": [
        OpenApiParameter(
            name="parent_path",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description='The folder, as storage holds it: no leading "/", e.g. `finance/`; '
            "empty or left out for the root.",
        ),
        OpenApiParameter(
            name="search",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description="Case-insensitive part of the name of a file or folder, anywhere in "
            "the tree. Not together with parent_path.",
        ),
        _ORG_ID,
    ],
    "responses": {
        200: RoleFileEntityPermissionListSerializer,
        400: OpenApiResponse(
            description='parent_path starting with "/", search together with parent_path '
            "(field `search`), or a built-in role without org_id (invalid, with `errors`)."
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _FORBIDDEN_403,
        404: _NOT_FOUND_404,
    },
    "examples": [
        OpenApiExample(
            "Inside finance/",
            value={
                "results": [
                    {
                        "entity_id": 31,
                        "path": "finance/2026/",
                        "name": "2026",
                        "item_type": "folder",
                        "actions": ["read"],
                        "source": "own",
                        "inherited_from": None,
                        "items_inside_differ": True,
                        "own_rules_inside": 3,
                        "editable_actions": ["create", "read", "update"],
                    },
                    {
                        "entity_id": 32,
                        "path": "finance/a.csv",
                        "name": "a.csv",
                        "item_type": "file",
                        "actions": ["read", "update"],
                        "source": "inherited",
                        "inherited_from": "finance/",
                        "items_inside_differ": False,
                        "own_rules_inside": 0,
                        "editable_actions": ["read", "update"],
                    },
                ],
                "own_rule_summary": {
                    "rules": 1,
                    "rules_with_action": {"read": 1},
                    "rules_without_action": {"create": 1, "update": 1, "delete": 1, "export": 1},
                    "has_items_without_rule": True,
                },
                "more_matches": False,
            },
            response_only=True,
        )
    ],
}

_NEW_ROLE_ORG_ID = OpenApiParameter(
    name="org_id",
    location=OpenApiParameter.QUERY,
    type=OpenApiTypes.INT,
    required=False,
    description=(
        "The organization the role is created in, whose items are listed. Required with a "
        "JWT; a USER API key lists its own organization's items, whatever this names."
    ),
)

_NEW_ROLE_ROWS_DESCRIPTION = (
    "For a role being created, which holds nothing yet: every row has no `actions` and "
    "`source` default_actions, and `own_rule_summary` counts no rules. Only items the "
    "caller can view are listed, never items in the recycle bin or shared built-in items. "
    "`editable_actions` lists the permissions the caller may turn on for the item (their "
    "own permissions on it)."
)


def _for_a_new_role(schema: dict, *, summary: str, description: str) -> dict:
    """Return `schema` restated for a role being created: `org_id` names the organization,
    refused like role create."""
    parameters = [parameter for parameter in schema["parameters"] if parameter is not _ORG_ID]
    return {
        "summary": summary,
        "description": f"{description} {_NEW_ROLE_ROWS_DESCRIPTION}",
        "parameters": [*parameters, _NEW_ROLE_ORG_ID],
        "responses": {
            **schema["responses"],
            400: OpenApiResponse(
                description="Missing or invalid org_id, or a query the role variant refuses "
                "too (invalid, with `errors`)."
            ),
            403: admin_read_forbidden_403("Caller holds ROLES create in no organization."),
            404: OpenApiResponse(
                description="An organization that does not exist or where the caller cannot "
                "create roles (organization_not_found), answered alike."
            ),
        },
    }


NEW_ROLE_ENTITY_PERMISSIONS_LIST_GET = _for_a_new_role(
    ROLE_ENTITY_PERMISSIONS_LIST_GET,
    summary="Items of one kind of an organization, for a role being created",
    description="Paginated, newest first; ?search= narrows by name.",
)

NEW_ROLE_FILE_ENTITY_PERMISSIONS_GET = _for_a_new_role(
    ROLE_FILE_ENTITY_PERMISSIONS_GET,
    summary="One folder of an organization's file tree, or a search of it, for a role being "
    "created",
    description=(
        "The files and folders directly in ?parent_path=, folders first. With ?search=, the "
        "first 50 items by path whose name holds the text, ignoring case, each with every "
        "folder above it the caller can view; `more_matches` tells that more matched."
    ),
)
