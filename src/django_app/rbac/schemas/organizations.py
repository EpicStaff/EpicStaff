"""OpenAPI schemas for the organization admin endpoints (/api/admin/organizations/).

Principle-level descriptions only; detailed behavior is documented in
docs/rbac/organization_management.md. list / retrieve / partial_update are
permission-aware (ORGANIZATIONS bits); create / deactivate / reactivate /
destroy are platform-level and superadmin-only.
"""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from rbac.serializers.delete import OrganizationDeleteReportSerializer
from rbac.serializers.organizations import (
    OrganizationCreateRequestSerializer,
    OrganizationListResponseSerializer,
    OrganizationRenameRequestSerializer,
    OrganizationResponseSerializer,
    OrganizationSettingsUpdateSerializer,
    OrganizationSpendSerializer,
    OrganizationSpendUpdateSerializer,
)

ORGANIZATIONS_LIST_GET = {
    "summary": "List organizations (permission-aware)",
    "responses": {200: OrganizationListResponseSerializer(many=True)},
}

ORGANIZATIONS_RETRIEVE_GET = {
    "summary": "Get one organization (settings surface)",
    "responses": {
        200: OrganizationResponseSerializer,
        404: OpenApiResponse(description="Organization not found or not accessible"),
    },
}

ORGANIZATIONS_CREATE_POST = {
    "summary": "Create an organization (superadmin)",
    "request": OrganizationCreateRequestSerializer,
    "responses": {
        201: OrganizationResponseSerializer,
        400: OpenApiResponse(description="Validation error or duplicate name"),
    },
}

ORGANIZATIONS_UPDATE_PATCH = {
    "summary": "Rename an organization and/or set its audit retention (ORGANIZATIONS.UPDATE or superadmin)",
    "request": OrganizationRenameRequestSerializer,
    "responses": {
        200: OrganizationResponseSerializer,
        400: OpenApiResponse(description="Validation error or duplicate name"),
        404: OpenApiResponse(description="Organization not found or not accessible"),
    },
}

ORGANIZATIONS_DEACTIVATE_POST = {
    "summary": "Deactivate an organization (superadmin)",
    "responses": {
        200: OrganizationResponseSerializer,
        400: OpenApiResponse(description="Cannot deactivate the last active organization"),
        404: OpenApiResponse(description="Organization not found"),
    },
}

ORGANIZATIONS_REACTIVATE_POST = {
    "summary": "Reactivate an organization (superadmin)",
    "responses": {
        200: OrganizationResponseSerializer,
        404: OpenApiResponse(description="Organization not found"),
    },
}

ORGANIZATIONS_DESTROY_DELETE = {
    "summary": "Permanently delete an organization (superadmin) — or preview with ?dry_run=true",
    "description": (
        "Real delete (dry_run=false) requires the JSON body "
        '`{"verification_phrase": "delete-<organization name>"}`, matched exactly '
        "(case-sensitive, no trimming). The body is ignored when dry_run=true."
    ),
    "parameters": [
        OpenApiParameter(
            name="dry_run",
            type=OpenApiTypes.BOOL,
            location=OpenApiParameter.QUERY,
            description=(
                "If true, report what would be deleted and delete nothing. A value "
                "that is not a boolean, a blank or a repeated dry_run is rejected with 400."
            ),
        )
    ],
    "responses": {
        200: OrganizationDeleteReportSerializer,
        400: OpenApiResponse(
            description=(
                "default_organization_not_deletable, last_organization, "
                "invalid_verification_phrase (phrase missing or not matching), "
                "or invalid (malformed dry_run, malformed body or non-string phrase)"
            )
        ),
        404: OpenApiResponse(description="Organization not found"),
    },
}

ORGANIZATION_SETTINGS_UPDATE = {
    "summary": "Update settings for the caller's own organization",
    "description": (
        "Update org-level settings for the active organization "
        "(resolved from `X-Organization-Id`, not a URL id — self-service, "
        "not the superadmin org CRUD surface). Currently exposes only "
        "`audit_retention_days` (0 = unlimited, the default). Gated on "
        "ORGANIZATIONS:update, not AUDIT permissions — retention is a "
        "general org setting, not audit data itself."
    ),
    "request": OrganizationSettingsUpdateSerializer,
    "responses": {
        200: OrganizationResponseSerializer,
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "Validation error — audit_retention_days missing, negative, "
                "or above 36500 (100 years)."
            ),
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Caller lacks ORGANIZATIONS:update in the active organization.",
        ),
    },
}

_SPEND_COMMON_RESPONSES = {
    401: UNAUTHORIZED_401_RESPONSE,
    403: OpenApiResponse(
        response=OpenApiTypes.OBJECT,
        description="Caller lacks ORGANIZATIONS:update in the active organization, or used an API key.",
    ),
    404: OpenApiResponse(
        response=OpenApiTypes.OBJECT,
        description="`X-Organization-Id` names an organization the caller is not a member of.",
    ),
    503: OpenApiResponse(
        response=OpenApiTypes.OBJECT,
        description="The live spend in Redis cannot be read or written (`code`: `spend_unavailable`).",
    ),
}

ORGANIZATION_SPEND_GET = {
    "summary": "Get the active organization's spend limits and current spend",
    "description": (
        "The active organization (from `X-Organization-Id`) and its USD spend limit per UTC "
        "calendar period (day, week starting Monday, month, year), with what it has spent in "
        "each current period, read live. `state` is `none` without a limit, `warning` from "
        "80% of it and `reached` at it; while a limit is reached, new flow runs with agent or "
        "task nodes are refused with 429. Costs are estimates from token counts and model prices."
    ),
    "responses": {200: OrganizationSpendSerializer, **_SPEND_COMMON_RESPONSES},
}

ORGANIZATION_SPEND_UPDATE = {
    "summary": "Set or remove the active organization's spend limits",
    "description": (
        "Partial: a period left out of `limits` keeps its limit, and `null` removes it. A "
        "limit is a positive USD amount with at most 2 decimal places, sent as a string or a "
        "number. Takes effect for new LLM calls at once."
    ),
    "request": OrganizationSpendUpdateSerializer,
    "responses": {
        200: OrganizationSpendSerializer,
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "Validation error; each item's `attr` names the period (`limits.week`): a limit "
                "of 0 or less, above 999999999.99, with more than 2 decimal places, blank or not "
                "a number, or an unknown period. No `limits` at all has `attr` `limits`."
            ),
        ),
        **_SPEND_COMMON_RESPONSES,
    },
}
