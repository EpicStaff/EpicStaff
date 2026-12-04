from ai_models.serializers.default_config_serializers import DefaultModelsSerializer
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.quickstart_serializers import (
    QuickstartApplySerializer,
    QuickstartSerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

DEFAULT_MODELS_GET = {
    "summary": "Get default models",
    "description": "Returns the current default models configuration.",
    "responses": {
        200: DefaultModelsSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Not found",
            examples=[
                OpenApiExample(
                    "Not found",
                    value={"detail": "Not found."},
                    response_only=True,
                ),
            ],
        ),
    },
}

DEFAULT_MODELS_PUT = {
    "summary": "Update default models",
    "description": "Updates the default models configuration with the provided values.",
    "responses": {
        200: DefaultModelsSerializer,
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Validation Error",
            examples=[
                OpenApiExample(
                    "Validation error",
                    value={"field": ["This field is required."]},
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Not found",
            examples=[
                OpenApiExample(
                    "Not found",
                    value={"detail": "Not found."},
                    response_only=True,
                ),
            ],
        ),
    },
}

QUICKSTART_GET = {
    "summary": "Get quickstart status",
    "description": "Returns the list of supported LLM providers, the last applied quickstart configuration, and whether the current setup is synced.",
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="List of supported providers",
            examples=[
                OpenApiExample(
                    "Quickstart status",
                    value={
                        "supported_providers": ["openai", "anthropic"],
                        "last_config": {"config_name": "openai_config"},
                        "is_synced": True,
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        500: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Failed to retrieve quickstart status",
            examples=[
                OpenApiExample(
                    "Internal server error",
                    value={"detail": "Failed to retrieve quickstart status"},
                    response_only=True,
                ),
            ],
        ),
    },
}

QUICKSTART_POST = {
    "summary": "Initiate quickstart",
    "description": (
        "Initiates the quickstart process for a specified provider, creating default "
        "configurations and resources as needed. Supply exactly one of `api_key` "
        "(cold start) or `api_key_secret_id` (reuse an existing Secret, which needs the "
        "`Use` permission on Secrets). The key is attached to the provider's built-in "
        "catalog model; if only the organization's own model of that name exists and it "
        "has a custom `base_url`, the request is refused with a 400 and nothing is created."
    ),
    "request": QuickstartSerializer,
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Quickstart initiated successfully",
            examples=[
                OpenApiExample(
                    "Quickstart success",
                    value={
                        "detail": "Quickstart initiated successfully!",
                        "config_name": "openai_config",
                        "configs": {
                            "config_name": "openai_config",
                            "llm_config": {},
                            "embedding_config": {},
                            "realtime_config": {},
                            "realtime_transcription_config": {},
                        },
                    },
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Invalid input or quickstart error",
            examples=[
                OpenApiExample(
                    "Quickstart error",
                    value={
                        "detail": "Error quickstart",
                        "error": "Unsupported provider: anthropic. Supported providers: "
                        "openai, gemini, cohere, mistral",
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        500: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Unexpected quickstart failure; nothing is created",
            examples=[
                OpenApiExample(
                    "Quickstart failure",
                    value={
                        "detail": "Error quickstart",
                        "error": "Quickstart failed. Please try again or contact support.",
                    },
                    response_only=True,
                ),
            ],
        ),
    },
}

QUICKSTART_APPLY_POST = {
    "summary": "Apply quickstart configuration",
    "description": (
        "Points the organization's default models at its latest quickstart configuration: "
        "the quickstart LLM config becomes the agent, agent function calling, Flow "
        "Assistant and Classification Decision Table default, and the quickstart embedding "
        "config the embedding default. Voice and transcription defaults are never changed. "
        "With `overwrite` false (the default) only empty defaults are filled; with `true` "
        "the defaults that are already set are replaced too."
    ),
    "request": QuickstartApplySerializer,
    "examples": [
        OpenApiExample(
            "Fill only empty defaults",
            value={"overwrite": False},
            request_only=True,
        ),
        OpenApiExample(
            "Replace every default",
            value={"overwrite": True},
            request_only=True,
        ),
    ],
    "responses": {
        200: DefaultModelsSerializer,
        400: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Validation Error",
            examples=[
                OpenApiExample(
                    "Invalid overwrite flag",
                    value={
                        "code": "invalid",
                        "message": "overwrite: Must be a valid boolean.",
                        "status_code": 400,
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="No quickstart config found",
            examples=[
                OpenApiExample(
                    "No quickstart config",
                    value={"detail": "No quickstart config found. Run POST /quickstart/ first."},
                    response_only=True,
                ),
            ],
        ),
    },
}
