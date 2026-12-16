from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from rbac.models.enums import ResourceType
from tables.swagger_schemas.bulk_delete_schemas import bulk_delete_post_schema
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE, error_example

INIT_REALTIME_POST = {
    "summary": "Initialize a realtime agent session",
    "description": (
        "Initializes a realtime agent session for a `RealtimeAgentDefinition` "
        "(pass `agent_definition_id`)."
    ),
    "responses": {
        201: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Realtime agent created successfully",
            examples=[
                OpenApiExample(
                    "Realtime agent created",
                    value={"connection_key": "abc123xyz"},
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Bad Request - Invalid Input",
            examples=[
                OpenApiExample(
                    "Validation error",
                    value=error_example(
                        "required", "This field is required.", "agent_definition_id"
                    ),
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
    },
}

_REALTIME_CONFIG = {"gate": ResourceType.LLM_CONFIGS, "bucket_types": (ResourceType.AGENTS,)}
OPENAI_REALTIME_CONFIG_BULK_DELETE_POST = bulk_delete_post_schema(
    model_name="OpenAIRealtimeConfig", **_REALTIME_CONFIG
)
ELEVENLABS_REALTIME_CONFIG_BULK_DELETE_POST = bulk_delete_post_schema(
    model_name="ElevenLabsRealtimeConfig", **_REALTIME_CONFIG
)
GEMINI_REALTIME_CONFIG_BULK_DELETE_POST = bulk_delete_post_schema(
    model_name="GeminiRealtimeConfig", **_REALTIME_CONFIG
)
