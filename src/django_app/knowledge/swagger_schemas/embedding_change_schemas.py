from ai_models.serializers.model_serializers.embedding_serializers import (
    EmbeddingConfigSerializer,
    EmbeddingModelSerializer,
)
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from tables.swagger_schemas.common_schemas import error_example

from knowledge.exceptions import EmbeddingIndexingInProgressException

# Built from the exception itself, so the documented text cannot drift from the real one.
_EXAMPLE_ERROR = EmbeddingIndexingInProgressException(["product-docs", "support-faq"])

EMBEDDING_INDEXING_IN_PROGRESS_409_RESPONSE = OpenApiResponse(
    response=OpenApiTypes.OBJECT,
    description=(
        f"`{EmbeddingIndexingInProgressException.default_code}`: the change would give an "
        "embedder other vectors while a RAG embedded with it is indexing. Nothing was "
        "saved. `context.collections` names the collections of the caller's organization "
        "that are indexing now; a collection of another organization is never named, so "
        "the list can be empty. Stop their indexing, or wait for it to finish, and retry."
    ),
    examples=[
        OpenApiExample(
            "Embedding indexing in progress",
            value=error_example(
                EmbeddingIndexingInProgressException.default_code,
                str(_EXAMPLE_ERROR.detail),
                context=_EXAMPLE_ERROR.context,
                status_code=409,
            ),
            response_only=True,
            status_codes=["409"],
        ),
    ],
)

EMBEDDING_CONFIG_UPDATE = {
    "description": (
        "A change of `model` or of `parameters.dimensions` gives the config other "
        "vectors: every RAG embedded with it that holds vectors is marked outdated and "
        "needs reindexing. While one of those RAGs is indexing, such a change is refused "
        "with 409. Other fields (`custom_name`, `parameters.task_type`, `tags`, "
        "`is_visible`) can be changed at any time."
    ),
    "responses": {200: EmbeddingConfigSerializer, 409: EMBEDDING_INDEXING_IN_PROGRESS_409_RESPONSE},
}

EMBEDDING_MODEL_UPDATE = {
    "description": (
        "A change of a custom model's `name` or `embedding_provider` gives every config "
        "on it other vectors: every RAG embedded with those configs that holds vectors is "
        "marked outdated and needs reindexing. While one of those RAGs is indexing, such "
        "a change is refused with 409."
    ),
    "responses": {200: EmbeddingModelSerializer, 409: EMBEDDING_INDEXING_IN_PROGRESS_409_RESPONSE},
}
