from drf_spectacular.utils import OpenApiResponse
from rest_framework import serializers
from tables.clients.errors import KnowledgeGraphNotIndexedError
from tables.swagger_schemas.common_schemas import (
    INTERNAL_SERVER_ERROR_500_RESPONSE,
    PAGE_PARAMETERS,
    UNAUTHORIZED_401_RESPONSE,
    paged_object_serializer,
)

from knowledge.serializers.graph_rag_serializers import GraphRagDocumentListSerializer

GRAPH_RAG_DOCUMENTS_LIST_GET = {
    "parameters": PAGE_PARAMETERS,
    "responses": {
        200: paged_object_serializer(
            "GraphRagDocumentsPage",
            graph_rag_id=serializers.IntegerField(),
            total_documents=serializers.IntegerField(help_text="Documents on all pages."),
            documents=GraphRagDocumentListSerializer(many=True),
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        404: OpenApiResponse(description="GraphRag not found"),
        500: INTERNAL_SERVER_ERROR_500_RESPONSE,
    },
}

# Upstream errors reach the browser through utils/exception_handler.py as
# the error envelope {type, errors: [{code, detail, attr, context}]}.
GRAPH_INDEX_READ_RESPONSES = {
    200: OpenApiResponse(description="Data read from the graph index output"),
    400: OpenApiResponse(description="Invalid query parameter or unsupported table"),
    404: OpenApiResponse(description="GraphRag, entity or relationship not found"),
    409: OpenApiResponse(
        description=(
            f"code={KnowledgeGraphNotIndexedError.code}: the graph has not been indexed yet"
        )
    ),
    502: OpenApiResponse(description="knowledge_new failed"),
    503: OpenApiResponse(description="knowledge_new unreachable"),
    504: OpenApiResponse(description="knowledge_new timed out"),
}
