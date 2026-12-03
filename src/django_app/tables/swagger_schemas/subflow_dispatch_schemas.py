from drf_spectacular.utils import OpenApiResponse

from tables.serializers.subflow_dispatch_serializers import (
    SubflowDispatchRequestSerializer,
    SubflowDispatchResultSerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE


def _not_started(description: str) -> OpenApiResponse:
    return OpenApiResponse(SubflowDispatchResultSerializer, description=description)


SUBFLOW_DISPATCH_POST = {
    "summary": "Start a dispatched subflow (crew only)",
    "description": (
        "Starts the flow of a Subflow node with separate_session on as a new root session "
        "of the running session's organization. System API key only. Every answer except "
        "401 and 403 carries the dispatch result; `error` is a short public reason."
    ),
    "request": SubflowDispatchRequestSerializer,
    "responses": {
        201: SubflowDispatchResultSerializer,
        400: _not_started(
            "Malformed body, or the child failed to start; session_id names the failed child."
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(description="The caller is not the system API key."),
        404: _not_started("Unknown session, node or subflow, or a subflow of another org."),
        409: _not_started("The session is not running, or its dispatch limit is reached."),
        503: _not_started(
            "The run was refused, for example the organization is inactive, or the plugin "
            "that started the session can no longer start flows."
        ),
    },
}
