"""OpenAPI schemas for the active organization's spend endpoint (/api/organizations/spend/)."""

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiResponse

from tables.serializers.organization_spend_serializers import (
    OrganizationSpendSerializer,
    OrganizationSpendUpdateSerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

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
