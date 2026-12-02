"""OpenAPI schemas for the API key endpoints.

Principle-level descriptions only; detailed behavior is documented in
docs/rbac/api_keys.md.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from rbac.access.gates import DenyApiKeyAuth
from rbac.schemas.admin_surface import (
    SYSTEM_KEY_REJECTED_EXAMPLE,
    admin_write_forbidden_403,
    permission_denied_example,
)
from rbac.serializers.api_keys import (
    ApiKeyAdminSerializer,
    ApiKeyCreateRequestSerializer,
    ApiKeyCreateResponseSerializer,
    ApiKeySerializer,
)

_API_KEY_ON_JWT_ONLY_ENDPOINT_EXAMPLE = permission_denied_example(
    "API key caller", DenyApiKeyAuth.message
)

_JWT_ONLY_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description="Key management requires a JWT session — API-key callers are rejected.",
    examples=[_API_KEY_ON_JWT_ONLY_ENDPOINT_EXAMPLE],
)

_ADMIN_LIST_403_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        "Caller holds api_keys read in no organization, or a forbidden ?org_ids= "
        "entry (permission_denied). No API key can list here: the system key is "
        "rejected by the admin-surface gate, a USER key by the JWT-only gate."
    ),
    examples=[SYSTEM_KEY_REJECTED_EXAMPLE, _API_KEY_ON_JWT_ONLY_ENDPOINT_EXAMPLE],
)

_ADMIN_RETIRE_403_RESPONSE = admin_write_forbidden_403(
    "Caller holds api_keys delete in no organization, or can see the key "
    "(api_keys read in the key's organization) but may not retire it "
    "(permission_denied)."
)

_NOT_FOUND_404_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description="Key does not exist in the caller's scope.",
    examples=[
        OpenApiExample(
            "Unknown key",
            value={
                "type": "client_error",
                "errors": [
                    {
                        "code": "api_key_not_found",
                        "detail": "API key not found.",
                        "attr": None,
                        "context": None,
                    }
                ],
            },
            response_only=True,
            status_codes=["404"],
        ),
    ],
)

PROFILE_API_KEYS_GET = {
    "summary": "List my API keys",
    "description": (
        "Returns the caller's own API keys, newest first. Only metadata is "
        "returned — never the raw key or its hash. `status` is computed: "
        "active / expired / revoked."
    ),
    "responses": {
        200: ApiKeySerializer(many=True),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _JWT_ONLY_403_RESPONSE,
    },
}

PROFILE_API_KEYS_POST = {
    "summary": "Create an API key (raw key returned once)",
    "description": (
        "Creates a personal API key bound to `org_id`; the key works only in "
        "that organization. The caller must be a member of it (a superadmin may "
        "pick any active organization). `expires_in_days`: omit for the 90-day "
        "default, send null for a non-expiring key. The raw key appears only "
        "in this response. At most 5 active keys per user and organization."
    ),
    "request": ApiKeyCreateRequestSerializer,
    "responses": {
        201: ApiKeyCreateResponseSerializer,
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Validation error or active-key limit reached.",
            examples=[
                OpenApiExample(
                    "Key limit reached",
                    value={
                        "type": "client_error",
                        "errors": [
                            {
                                "code": "api_key_limit_exceeded",
                                "detail": "ApiKeyLimitExceededError: Maximum number of active API keys "
                                "in this organization reached (5). Revoke or delete an existing "
                                "key first.",
                                "attr": None,
                                "context": None,
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["400"],
                ),
                OpenApiExample(
                    "Validation error",
                    value={
                        "type": "client_error",
                        "errors": [
                            {
                                "code": "invalid",
                                "detail": "Organization is required.",
                                "attr": "org_id",
                                "context": None,
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["400"],
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "API-key caller (key management requires a JWT session), the caller "
                "is not a member of `org_id` (org_membership_required), or the caller is "
                "a member or superadmin and `org_id` is deactivated (organization_deactivated)."
            ),
            examples=[
                _API_KEY_ON_JWT_ONLY_ENDPOINT_EXAMPLE,
                OpenApiExample(
                    "Not a member of the organization",
                    value={
                        "type": "client_error",
                        "errors": [
                            {
                                "code": "org_membership_required",
                                "detail": "You are not a member of this organization.",
                                "attr": None,
                                "context": None,
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["403"],
                ),
                OpenApiExample(
                    "Organization deactivated",
                    value={
                        "type": "client_error",
                        "errors": [
                            {
                                "code": "organization_deactivated",
                                "detail": "This organization has been deactivated.",
                                "attr": None,
                                "context": None,
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["403"],
                ),
            ],
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Superadmin named an organization that does not exist.",
            examples=[
                OpenApiExample(
                    "Unknown organization",
                    value={
                        "type": "client_error",
                        "errors": [
                            {
                                "code": "organization_not_found",
                                "detail": "Organization not found.",
                                "attr": None,
                                "context": None,
                            }
                        ],
                    },
                    response_only=True,
                    status_codes=["404"],
                ),
            ],
        ),
    },
    "examples": [
        OpenApiExample(
            "Default expiry (90 days)",
            value={"name": "my-mcp-client", "org_id": 1},
            request_only=True,
        ),
        OpenApiExample(
            "Custom expiry",
            value={"name": "ci-pipeline", "org_id": 1, "expires_in_days": 30},
            request_only=True,
        ),
        OpenApiExample(
            "Never expires",
            value={"name": "long-lived-integration", "org_id": 1, "expires_in_days": None},
            request_only=True,
        ),
    ],
}

PROFILE_API_KEY_REVOKE_POST = {
    "summary": "Revoke my API key (kept for audit)",
    "description": ("Disables the key immediately; the record stays listed. Idempotent."),
    "request": None,
    "responses": {
        200: ApiKeySerializer,
        401: UNAUTHORIZED_401_RESPONSE,
        403: _JWT_ONLY_403_RESPONSE,
        404: _NOT_FOUND_404_RESPONSE,
    },
}

PROFILE_API_KEY_DELETE = {
    "summary": "Delete my API key",
    "description": "Permanently removes the key and its record.",
    "responses": {
        204: OpenApiResponse(description="Deleted"),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _JWT_ONLY_403_RESPONSE,
        404: _NOT_FOUND_404_RESPONSE,
    },
}

API_KEYS_MANAGEMENT_LIST = {
    "summary": "List members' API keys",
    "description": (
        "Keys of every organization where the caller holds api_keys read; each "
        "key belongs to one organization (`org_id`, `org_name`). Superadmins see "
        "all. System keys never appear, and superadmin-owned keys are visible "
        "only to superadmins."
    ),
    "parameters": [
        OpenApiParameter(
            name="org_ids",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Comma-separated organization ids to restrict the list to (matched against the key's organization).",
        ),
        OpenApiParameter(
            name="user",
            type=OpenApiTypes.INT,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Filter by owner user id.",
        ),
        OpenApiParameter(
            name="status",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            required=False,
            enum=["active", "expired", "revoked"],
            description="Filter by computed key status.",
        ),
        OpenApiParameter(
            name="search",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Case-insensitive match on key name or prefix.",
        ),
        OpenApiParameter(
            name="page",
            type=OpenApiTypes.INT,
            location=OpenApiParameter.QUERY,
            required=False,
            description="1-based page number.",
        ),
        OpenApiParameter(
            name="page_size",
            type=OpenApiTypes.INT,
            location=OpenApiParameter.QUERY,
            required=False,
            description="Items per page (default 50, max 200).",
        ),
    ],
    "responses": {
        200: OpenApiResponse(description="Paginated API keys."),
        400: OpenApiResponse(
            description=(
                "Invalid `status` or `user` filter (invalid), or a malformed "
                "org_ids value (org_context_required)."
            )
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _ADMIN_LIST_403_RESPONSE,
    },
}

API_KEYS_MANAGEMENT_REVOKE_POST = {
    "summary": "Revoke a member's API key",
    "description": (
        "Requires api_keys delete in the key's organization; the owner's other "
        "organizations grant nothing. A key outside the caller's reach is 404."
    ),
    "request": None,
    "responses": {
        200: ApiKeyAdminSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
        403: _ADMIN_RETIRE_403_RESPONSE,
        404: _NOT_FOUND_404_RESPONSE,
    },
}

API_KEYS_MANAGEMENT_DELETE = {
    "summary": "Delete a member's API key",
    "description": (
        "Requires api_keys delete in the key's organization; the owner's other "
        "organizations grant nothing. Removes the record; revoke instead to keep it."
    ),
    "responses": {
        204: OpenApiResponse(description="Deleted"),
        401: UNAUTHORIZED_401_RESPONSE,
        403: _ADMIN_RETIRE_403_RESPONSE,
        404: _NOT_FOUND_404_RESPONSE,
    },
}
