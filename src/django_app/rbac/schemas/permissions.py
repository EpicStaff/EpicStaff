"""OpenAPI schemas for the permission-introspection endpoints
(/api/permissions/*).

Principle-level descriptions only; detailed behavior is documented in
docs/rbac/roles_and_permissions.md.
"""

from drf_spectacular.utils import OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from rbac.serializers.permissions import (
    CatalogResponseSerializer,
    MyOrgsPermissionsResponseSerializer,
    PermissionsMeResponseSerializer,
)

PERMISSIONS_CATALOG_GET = {
    "summary": "Permission catalog (resource types x permissions)",
    "description": (
        "Static taxonomy that drives the permission-matrix UI. Caller- and "
        "org-independent; safe to cache."
    ),
    "responses": {
        200: CatalogResponseSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
    },
}

PERMISSIONS_ME_GET = {
    "summary": "My effective permissions in the active org",
    "description": (
        "The caller's role and permissions in the org named by "
        "X-Organization-Id. `permissions` maps resource_type → action codes, "
        'or is "*" for a superadmin.'
    ),
    "responses": {
        200: PermissionsMeResponseSerializer,
        400: OpenApiResponse(
            description="Missing or non-integer X-Organization-Id (org_context_required)."
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            description=(
                "Caller is not a member of the org (org_membership_required), or is "
                "a member or superadmin and the org is deactivated (organization_deactivated)."
            )
        ),
        404: OpenApiResponse(description="Organization not found."),
    },
}

PERMISSIONS_ME_ORGS_GET = {
    "summary": "My per-org permissions across all my orgs",
    "description": (
        "The caller's permissions in every org they belong to, in one call — "
        "drives the admin nav, org filters, and per-org permission gating. Takes "
        'no header. A superadmin gets {is_superadmin: true, permissions: "*"} '
        "with no `orgs` array. A USER API key caller, a superadmin's too, gets "
        "`orgs` with the key's org alone."
    ),
    "responses": {
        200: MyOrgsPermissionsResponseSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
    },
}
