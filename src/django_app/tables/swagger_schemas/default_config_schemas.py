from ai_models.serializers.default_config_serializers import DefaultModelsSerializer
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.quickstart_serializers import (
    QuickstartApplySerializer,
    QuickstartSerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE, error_example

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
                    value=error_example("not_found", "Not found.", status_code=404),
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
                    value=error_example(
                        "incorrect_type",
                        "Incorrect type. Expected pk value, received str.",
                        "agent_llm_config",
                    ),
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
                    value=error_example("not_found", "Not found.", status_code=404),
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
                    value=error_example("unknown", "Internal server error.", status_code=500),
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
                    value=error_example(
                        "quickstart_refused",
                        "Unsupported provider: anthropic. Supported providers: "
                        "openai, gemini, cohere, mistral",
                    ),
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        409: OpenApiResponse(
            response=OpenApiTypes.STR,
            description=(
                "Other requests kept changing the provider's model; nothing is created. Try again."
            ),
            examples=[
                OpenApiExample(
                    "Model changed",
                    value=error_example(
                        "quickstart_conflict",
                        "The model 'gpt-6-luna' was changed while quickstart was running. Try again.",
                        status_code=409,
                    ),
                    response_only=True,
                ),
            ],
        ),
        500: OpenApiResponse(
            response=OpenApiTypes.STR,
            description="Unexpected quickstart failure; nothing is created",
            examples=[
                OpenApiExample(
                    "Quickstart failure",
                    value=error_example(
                        "quickstart_failed",
                        "Quickstart failed. Please try again or contact support.",
                        status_code=500,
                    ),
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
        "the quickstart LLM config becomes the agent, Flow Assistant and Classification "
        "Decision Table default, and the quickstart embedding "
        "config the embedding default. "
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
                    value=error_example("invalid", "Must be a valid boolean.", "overwrite"),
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
                    value=error_example(
                        "quickstart_not_found",
                        "No quickstart config found. Run POST /quickstart/ first.",
                        status_code=404,
                    ),
                    response_only=True,
                ),
            ],
        ),
    },
}
