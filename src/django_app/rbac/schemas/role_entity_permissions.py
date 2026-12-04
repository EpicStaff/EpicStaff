"""OpenAPI schemas for the role editor's item lists (/api/admin/roles/{id}/entity-permissions/).

Like every role-admin endpoint they do NOT use the X-Organization-Id header: a custom
role is read in its own organization, a built-in role in `?org_id=`.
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
    "built-in items. `actions` and `source` describe the role in the URL; "
    "`editable_actions` are the actions the caller may turn on in an own rule of the item "
    "(their own actions on it; empty for a built-in role)."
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
    "summary": "Items of one kind with a role's actions on each",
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
            },
            response_only=True,
        )
    ],
}

ROLE_FILE_ENTITY_PERMISSIONS_GET = {
    "summary": "One folder of the file tree with a role's actions on each item",
    "description": (
        "The files and folders directly in ?parent_path=, folders first. A file or folder "
        "without an own rule takes the rule of the nearest folder above it that has one "
        f"(`source` inherited, `inherited_from` that folder). {_ROWS_DESCRIPTION} "
        "Create is held by folders only."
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
        _ORG_ID,
    ],
    "responses": {
        200: RoleFileEntityPermissionListSerializer,
        400: OpenApiResponse(
            description='parent_path starting with "/", or a built-in role without org_id '
            "(invalid, with `errors`)."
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
                ]
            },
            response_only=True,
        )
    ],
}
