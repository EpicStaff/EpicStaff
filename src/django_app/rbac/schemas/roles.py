"""OpenAPI schemas for the role-admin endpoints (/api/admin/roles/).

Principle-level descriptions only; detailed behavior is documented in
docs/rbac/roles_and_permissions.md. These endpoints do NOT use the
X-Organization-Id header — the org is data (in the body on create,
derived from the row on read/update/delete) and the list is cross-org.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import (
    OpenApiExample,
    OpenApiParameter,
    OpenApiResponse,
    PolymorphicProxySerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from rbac.schemas.admin_surface import admin_read_forbidden_403, admin_write_forbidden_403
from rbac.serializers.entity_permissions import RoleAccessChangeSummarySerializer
from rbac.serializers.permissions import RoleResponseSerializer
from rbac.serializers.roles import (
    RoleDeletePreviewSerializer,
    RoleDeleteResultSerializer,
    RoleDuplicateResponseSerializer,
    RoleDuplicateSerializer,
    RoleListResponseSerializer,
    RoleWriteSerializer,
)

_FORBIDDEN_403 = admin_read_forbidden_403(
    "Caller lacks the required ROLES permission (permission_denied), or "
    "?org_ids= named an org the caller cannot read."
)

_WRITE_FORBIDDEN_DESCRIPTION = (
    "permission_denied (the caller can see the role but lacks this "
    "permission on ROLES in its org — a role they cannot see is a 404), "
    "permission_escalation_denied (granting a bit the caller doesn't "
    "hold), or built_in_role_immutable (target is a built-in role)."
)

_WRITE_FORBIDDEN_403 = admin_write_forbidden_403(_WRITE_FORBIDDEN_DESCRIPTION)

_DELETE_FORBIDDEN_403 = admin_write_forbidden_403(
    f"{_WRITE_FORBIDDEN_DESCRIPTION} Also cannot_delete_own_role — a caller "
    "may not delete the role they themselves hold, because the delete would "
    "reassign them to Viewer."
)

_NOT_FOUND_404 = OpenApiResponse(
    description=(
        "Role not found, or a custom role the caller cannot see — an org "
        "they are not a member of, or one where they hold neither ROLES "
        "read nor the attempted action (role_not_found — no existence leak)."
    )
)

_NAME_CONFLICT_400 = OpenApiResponse(
    description=(
        "Validation error, or a role with this name already exists in the org (role_name_conflict)."
    )
)

ROLES_LIST_GET = {
    "summary": "List roles across the caller's authorized orgs",
    "description": (
        "Built-in templates (once, in `built_in_roles`) plus custom roles "
        "(`results`, paginated) from every org the caller can read. Filter "
        "with ?org_ids=; omit for all readable orgs. Use "
        "?assignable_org_ids= instead to list only the roles the caller may "
        "assign — the response shape is identical. ?search= narrows both "
        "custom and built-in roles by name or description "
        "(case-insensitive). Each role carries `assigned_count` and an "
        "`assigned_by_org` breakdown, covering the orgs in scope for this "
        "request."
    ),
    "parameters": [
        OpenApiParameter(
            name="org_ids",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description=(
                "Comma-separated org ids to include, e.g. `10,20`. A "
                "forbidden org → 403. Omit for every org the caller can read."
            ),
        ),
        OpenApiParameter(
            name="assignable_org_ids",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description=(
                "Comma-separated org ids, parsed like ?org_ids=, restricting "
                "the response to roles the caller may actually assign in "
                "those orgs — the escalation ceiling applied as a filter. "
                "Supersedes ?org_ids= when both are sent. Built-in roles are "
                "included when assignable in at least one requested org, so "
                "one org gives an exact answer and several give a superset."
            ),
        ),
        OpenApiParameter(
            name="search",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            required=False,
            description=(
                "Case-insensitive text search on role name or description. "
                "Applied to both custom and built-in roles."
            ),
        ),
        OpenApiParameter(
            name="page",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.INT,
            required=False,
            description="Page number for the paginated `results`.",
        ),
        OpenApiParameter(
            name="page_size",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.INT,
            required=False,
            description="Items per page (default 50, max 200).",
        ),
    ],
    "responses": {
        200: RoleListResponseSerializer,
        400: OpenApiResponse(
            description=("Malformed org_ids or assignable_org_ids (org_context_required).")
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _FORBIDDEN_403,
    },
}

ROLES_RETRIEVE_GET = {
    "summary": "Single role with its full permission matrix",
    "responses": {
        200: RoleResponseSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
        403: _FORBIDDEN_403,
        404: _NOT_FOUND_404,
    },
}

ROLES_CREATE_POST = {
    "summary": "Create a custom role in an organization",
    "description": (
        "Creates an org-scoped custom role (org_id in the body). Requires "
        "ROLES create in that org; the caller can only grant permissions "
        "they themselves hold (ceiling rule). An empty `permissions` list "
        "is a valid 'no access' role. `permissions` are the role's permissions for new "
        "items: on the items that exist already the new role gets nothing from them. "
        "Send `give_actions_everywhere` too to give it permissions on every existing "
        "item of a kind."
    ),
    "request": RoleWriteSerializer,
    "responses": {
        201: RoleResponseSerializer,
        400: _NAME_CONFLICT_400,
        401: UNAUTHORIZED_401_RESPONSE,
        403: _WRITE_FORBIDDEN_403,
    },
    "examples": [
        OpenApiExample(
            "Billing Manager",
            value={
                "org_id": 10,
                "name": "Billing Manager",
                "description": "Manage billing secrets",
                "permissions": [{"resource_type": "secrets", "actions": ["read", "use"]}],
            },
            request_only=True,
        ),
        OpenApiExample(
            "No-access role",
            value={"org_id": 10, "name": "No Access", "permissions": []},
            request_only=True,
        ),
        OpenApiExample(
            "View on new flows and on every existing flow",
            value={
                "org_id": 10,
                "name": "Flow viewers",
                "permissions": [{"resource_type": "flows", "actions": ["read"]}],
                "give_actions_everywhere": [{"entity_kind": "flow", "actions": ["read"]}],
            },
            request_only=True,
        ),
    ],
}

ROLES_DUPLICATE_POST = {
    "summary": "Duplicate a role, with its own rules on items",
    "description": (
        "Creates a custom role holding the source role's permissions for new items. In the "
        "source's organization the copy also gets every own rule of the source, rules "
        "on items the caller cannot see or in the recycle bin included. Into another "
        "organization (`org_id`) only the permissions for new items are copied, and "
        "`entity_permissions_copied` is false. A built-in "
        "source needs `org_id`. Requires ROLES read on the source and ROLES create in "
        "the target organization; the whole copy is held to the ceiling rule, and a "
        "refused copy creates nothing."
    ),
    "request": RoleDuplicateSerializer,
    "responses": {
        201: RoleDuplicateResponseSerializer,
        400: _NAME_CONFLICT_400,
        401: UNAUTHORIZED_401_RESPONSE,
        403: admin_write_forbidden_403(
            "permission_denied (no ROLES create in the target organization), "
            "org_membership_required (the caller is not a member of the target "
            "organization) or "
            "permission_escalation_denied (the copy holds a permission the caller does not; "
            "of items the caller cannot view, `has_hidden_denied_entities` only says that "
            "there are some, never how many)."
        ),
        404: _NOT_FOUND_404,
    },
    "examples": [
        OpenApiExample(
            "Copy in the same organization",
            value={"name": "Support (copy)", "description": "Support with Refund bot editing"},
            request_only=True,
        ),
        OpenApiExample(
            "Copy into another organization",
            value={"name": "Support", "org_id": 20},
            request_only=True,
        ),
    ],
}

ROLES_UPDATE_PATCH = {
    "summary": "Edit a custom role (name / description / permissions / own rules on items)",
    "description": (
        "Partial update. If `permissions` is sent it fully replaces the "
        "role's permissions for new items; every permission needs `read` next to it. "
        "Adding permissions changes no existing item. Removing "
        "a permission from a type with per-item rules needs `keep_existing_item_actions`: "
        "true keeps it on every existing item (through a rule the save writes where "
        "needed), false removes it from every existing item of the type, as "
        "`remove_actions_everywhere` does; without it the save is refused with 400 on "
        "`permissions`, unless `remove_actions_everywhere` already removes those "
        "permissions from every kind of the type. "
        "`entity_permission_changes` sets or resets the role's permissions on "
        "single items; a folder with `include_inside` also has the role's rules "
        "removed on every item inside it that the caller can view, those in the "
        "recycle bin that a restore puts inside it judged as if restored, so those "
        "items follow the folder; a rule on an item the caller cannot view is not removed "
        "by the reset; like any rule, it is dropped once it holds exactly what the item "
        "then inherits, which changes no permission. "
        "`give_actions_everywhere` and `remove_actions_everywhere` give or take "
        "permissions on every stored item of a kind, hidden ones and those in the "
        "recycle bin included; an item `entity_permission_changes` lists, and "
        "every item inside a folder it lists with `include_inside` that the caller "
        "can view, keeps its own change. After every save "
        "a rule is stored only where an item's permissions differ from the role's "
        "permissions for new items (a file or folder: from what it inherits). An item that is "
        "missing, in the recycle bin, in another organization or hidden from "
        "the caller is refused as 'Not found.' (400). Built-in roles are "
        "immutable; the ceiling rule applies to added bits. Changes take "
        "effect for assignees on their next request. With ?dry_run=true the "
        "save runs and is rolled back: nothing is stored, and the response says "
        "what would change; a refused dry run answers exactly like the save."
    ),
    "parameters": [
        OpenApiParameter(
            name="dry_run",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.BOOL,
            required=False,
            description=(
                "If true, store nothing and return `changed` and `summary`: one line "
                "per change, then how many items gain or lose each permission. A number "
                "counts only the items the caller can view; the others are told as "
                '"some you don\'t have access to".'
            ),
        ),
    ],
    "request": RoleWriteSerializer,
    "responses": {
        200: PolymorphicProxySerializer(
            component_name="RoleUpdateOrPreview",
            serializers=[RoleResponseSerializer, RoleAccessChangeSummarySerializer],
            resource_type_field_name=None,
        ),
        400: _NAME_CONFLICT_400,
        401: UNAUTHORIZED_401_RESPONSE,
        403: _WRITE_FORBIDDEN_403,
        404: _NOT_FOUND_404,
    },
    "examples": [
        OpenApiExample(
            "Rename + narrow permissions",
            value={
                "name": "Billing L2",
                "permissions": [{"resource_type": "secrets", "actions": ["read"]}],
                "keep_existing_item_actions": True,
            },
            request_only=True,
        ),
        OpenApiExample(
            "Dry-run preview",
            value={
                "changed": True,
                "summary": [
                    "Future flow permissions: \N{MINUS SIGN} Export",
                    "Removed Export from 16 flows and from some you don't have access to.",
                    (
                        "Export will be removed from 12 flows and from some items you "
                        "don't have access to."
                    ),
                ],
            },
            response_only=True,
            status_codes=["200"],
        ),
        OpenApiExample(
            "Own rules on two flows: set one, remove the other",
            value={
                "entity_permission_changes": [
                    {"entity_kind": "flow", "entity_id": 12, "actions": ["read", "update"]},
                    {"entity_kind": "flow", "entity_id": 15, "actions": None},
                ],
            },
            request_only=True,
        ),
        OpenApiExample(
            "Take Export out of the future flow permissions and out of every existing flow",
            value={
                "permissions": [{"resource_type": "flows", "actions": ["read"]}],
                "keep_existing_item_actions": False,
            },
            request_only=True,
        ),
        OpenApiExample(
            "Take Edit out of every file and folder",
            value={"remove_actions_everywhere": [{"entity_kind": "file", "actions": ["update"]}]},
            request_only=True,
        ),
        OpenApiExample(
            "Give Edit on every flow, existing and new",
            value={
                "permissions": [{"resource_type": "flows", "actions": ["read", "update"]}],
                "give_actions_everywhere": [{"entity_kind": "flow", "actions": ["read", "update"]}],
            },
            request_only=True,
        ),
        OpenApiExample(
            "Reset a folder and every rule inside it",
            value={
                "entity_permission_changes": [
                    {
                        "entity_kind": "file",
                        "entity_id": 31,
                        "actions": None,
                        "include_inside": True,
                    },
                ],
            },
            request_only=True,
        ),
    ],
}

ROLES_DESTROY_DELETE = {
    "summary": "Delete a custom role — or preview with ?dry_run=true",
    "description": (
        "Deletes a custom role and reassigns its members to the built-in "
        "Viewer role (never evicts them). With ?dry_run=true nothing is "
        "deleted and the affected members are returned so the UI can warn "
        "first. Built-in roles are immutable, and a caller cannot delete the "
        "role they themselves hold."
    ),
    "parameters": [
        OpenApiParameter(
            name="dry_run",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.BOOL,
            required=False,
            description=(
                "If true, return the members that would be reassigned and delete nothing. "
                "A value that is not a boolean, a blank or a repeated dry_run is rejected "
                "with 400."
            ),
        ),
    ],
    "responses": {
        200: PolymorphicProxySerializer(
            component_name="RoleDeleteOrPreview",
            serializers=[RoleDeleteResultSerializer, RoleDeletePreviewSerializer],
            resource_type_field_name=None,
        ),
        400: OpenApiResponse(description="invalid (malformed dry_run)"),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _DELETE_FORBIDDEN_403,
        404: _NOT_FOUND_404,
    },
    "examples": [
        OpenApiExample(
            "Deleted",
            value={"reassigned_count": 5},
            response_only=True,
            status_codes=["200"],
        ),
        OpenApiExample(
            "Dry-run preview",
            value={
                "role_id": 101,
                "assigned_count": 5,
                "affected_users": [
                    {"user_id": 42, "email": "ann@example.com", "display_name": "Ann"}
                ],
            },
            response_only=True,
            status_codes=["200"],
        ),
    ],
}
