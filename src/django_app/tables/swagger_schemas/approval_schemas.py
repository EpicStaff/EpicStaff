from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse

APPROVAL_REQUESTS_SSE_GET = {
    "summary": "Subscribe to the caller's approval request events via SSE",
    "description": (
        "Starts a **Server-Sent Events (SSE)** stream of the approval requests that list the "
        "caller as an approver in organization `org_id`. Authenticated by a one-shot SSE "
        "`ticket`; the caller must be a member of the org. Event types:\n"
        "- **ready**: Sent once the stream is subscribed; data is `{}`\n"
        "- **approval**: A request opened or closed. `decided_by_display` names the member "
        "who decided; it is null for a request that opened, timed out or was cancelled\n"
        "- **fatal-error**: If the view crashes, so the frontend can close the connection\n\n"
        "Note: This is a streaming endpoint and won't produce a visible response in Swagger UI."
    ),
    "parameters": [
        OpenApiParameter(
            name="ticket",
            location=OpenApiParameter.QUERY,
            type=OpenApiTypes.STR,
            description="One-shot SSE ticket.",
            required=True,
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="SSE stream of approval request events (text/event-stream).",
            examples=[
                OpenApiExample(
                    "ready event",
                    value={"event": "ready", "data": {}},
                    response_only=True,
                    status_codes=["200"],
                ),
                OpenApiExample(
                    "approval event",
                    value={
                        "event": "approval",
                        "data": {
                            "request_id": 42,
                            "event": "closed",
                            "status": "approved",
                            "decided_by_display": "Jane Doe",
                        },
                    },
                    response_only=True,
                    status_codes=["200"],
                ),
            ],
        ),
        401: OpenApiResponse(description="Missing, expired or used ticket."),
        404: OpenApiResponse(
            description="Not a member of the org, or a USER API key of another org."
        ),
    },
}
