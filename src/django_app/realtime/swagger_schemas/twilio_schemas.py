from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiParameter, OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE, error_example

from realtime.services.webhook_reachability import TWILIO_NEEDS_PUBLIC_HTTPS

TWILIO_CHANNEL_PHONE_NUMBERS_GET = {
    "summary": "Return the list of incoming phone numbers from Twilio.",
    "description": "Fetches up to 100 incoming phone numbers for a Twilio account. "
    "Expects the Account SID and a Secret ID as query parameters. It resolves "
    "the auth token server-side from the stored `Secret` — the raw auth token "
    "is never exposed to the client. Each number includes its SID, "
    "phone number, friendly name, and currently configured voice URL.",
    "parameters": [
        OpenApiParameter(
            name="sid",
            type=OpenApiTypes.STR,
            location=OpenApiParameter.QUERY,
            required=True,
            description="The Twilio Account SID.",
        ),
        OpenApiParameter(
            name="auth_token_secret_id",
            type=OpenApiTypes.INT,
            location=OpenApiParameter.QUERY,
            required=True,
            description="The ID of the stored Secret containing the Twilio Auth Token.",
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="List of incoming phone numbers returned successfully.",
            examples=[
                OpenApiExample(
                    "Phone numbers list",
                    value={
                        "results": [
                            {
                                "sid": "PNxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
                                "phone_number": "+15551234567",
                                "friendly_name": "My Twilio Number",
                                "voice_url": "https://example.com/voice",
                            }
                        ]
                    },
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Request - Missing required query parameters.",
            examples=[
                OpenApiExample(
                    "Missing parameters",
                    value=error_example("required", "This query parameter is required.", "sid"),
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        502: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Gateway - Twilio API request failed.",
            examples=[
                OpenApiExample(
                    "Twilio API error",
                    value=error_example(
                        "twilio_request_failed",
                        "Failed to communicate with Twilio",
                        status_code=502,
                    ),
                    response_only=True,
                ),
            ],
        ),
    },
}

REALTIME_CHANNEL_LOOKUP_BY_TOKEN_GET = {
    "summary": "Resolve a RealtimeChannel by its unique token (internal, API-key only).",
    "description": "Looks up a RealtimeChannel directly by its unique `token` field, "
    "bypassing org-context scoping. The token is an unguessable UUID that is "
    "itself the authorization/lookup key — used by the `realtime` service to "
    "resolve which agent answers an inbound Twilio call, a request Twilio makes "
    "with no logged-in user and no `X-Organization-Id` header. Restricted to "
    "system API-key-authenticated callers (`IsSystemApiKeyAuthenticated`, "
    "`key_type=SYSTEM` only); a JWT session or a self-issued user API key "
    "cannot use this endpoint.",
    "parameters": [
        OpenApiParameter(
            name="token",
            type=OpenApiTypes.UUID,
            location=OpenApiParameter.QUERY,
            required=True,
            description="The RealtimeChannel's unique token.",
        ),
    ],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="Channel found and returned.",
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Request - missing token query param.",
            examples=[
                OpenApiExample(
                    "Missing token",
                    value=error_example("required", "This field is required.", "token"),
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Forbidden - caller is not authenticated with a system API key.",
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="No channel exists for the given token.",
        ),
    },
}

TWILIO_CONFIGURE_WEBHOOK_POST = {
    "summary": "Set the VoiceUrl on a Twilio phone number to the configured voice stream URL.",
    "description": "Configures the webhook on the specified Twilio phone number (by SID) to point at the "
    "application's voice endpoint, `<WEBHOOK_PUBLIC_BASE_URL>/voice/<channel token>`. "
    "Requires the channel's Twilio credentials and a `WEBHOOK_PUBLIC_BASE_URL` that is a "
    "public https address.",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Webhook URL configured successfully.",
            examples=[
                OpenApiExample(
                    "Webhook configured",
                    value={
                        "webhook_url": (
                            "https://example.com/voice/3f2b6c1e-8a4d-4e5f-9b7a-1c2d3e4f5a6b"
                        )
                    },
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Request - Missing or invalid input.",
            examples=[
                OpenApiExample(
                    "Missing phone_sid",
                    value=error_example(
                        "twilio_invalid_request", "phone_sid and channel_token are required"
                    ),
                    response_only=True,
                ),
                OpenApiExample(
                    "Missing Twilio credentials",
                    value=error_example(
                        "twilio_invalid_request",
                        "No Twilio credentials configured for this channel",
                    ),
                    response_only=True,
                ),
                OpenApiExample(
                    "No public https address",
                    value=error_example("twilio_invalid_request", TWILIO_NEEDS_PUBLIC_HTTPS),
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        502: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Gateway - Twilio API request failed.",
            examples=[
                OpenApiExample(
                    "Twilio API error",
                    value=error_example(
                        "twilio_request_failed",
                        "Failed to communicate with Twilio",
                        status_code=502,
                    ),
                    response_only=True,
                ),
            ],
        ),
    },
}
