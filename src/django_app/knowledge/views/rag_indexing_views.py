from typing import ClassVar

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema
from rbac.access.asserts import assert_org_permission
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedServiceViewSetMixin
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView
from src.shared.enums.knowledge_new import RAGStrategy
from tables.clients.errors import ClientResourceNotFoundError
from tables.services.secrets import SecretResolver
from tables.services.secrets.pinned_principal_rules import (
    assert_may_resolve_markers,
    pinned_principal_of_user,
)
from tables.services.secrets.secret_resolver import extract_secret_marker_names
from user_audit.read_only import reads_only

from knowledge.clients import KnowledgeClient
from knowledge.exceptions import InvalidChunkParametersException
from knowledge.models import GraphRag, NaiveRag
from knowledge.serializers.rag_indexing_serializers import (
    ProcessRagIndexingEstimateSerializer,
    ProcessRagIndexingSerializer,
)
from knowledge.services.collection_last_edit import record_rag_change
from knowledge.services.indexing_service import IndexingService
from knowledge.services.naive_rag_service import NaiveRagService
from knowledge.swagger_schemas.naive_rag_schemas import (
    CANCEL_RAG_INDEXING_DELETE,
    PROCESS_RAG_INDEXING_POST,
)


class RagOrgLookupMixin:
    """The RAG models by `rag_type` and the path to their owning org, for org-scoped lookups."""

    _RAG_MODELS = {"naive": NaiveRag, "graph": GraphRag}
    _RAG_ORG_PATH = "base_rag_type__source_collection__org_id"


class ProcessRagIndexingView(RagOrgLookupMixin, OrgScopedServiceViewSetMixin, APIView):
    """
    View for triggering RAG indexing (chunking + embedding).
    All business logic is handled by IndexingService.
    """

    @extend_schema(**PROCESS_RAG_INDEXING_POST)
    def post(self, request):
        serializer = ProcessRagIndexingSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rag_id = serializer.validated_data["rag_id"]
        rag_type = serializer.validated_data["rag_type"]
        document_config_ids = serializer.validated_data["document_config_ids"]

        org_id = self.get_active_org_id()
        model = self._RAG_MODELS.get(rag_type)
        if model is None:
            raise ValidationError({"rag_type": [f"Unknown rag_type '{rag_type}'."]})
        rag = self.get_in_active_org_or_404(model, rag_id, self._RAG_ORG_PATH)
        assert_org_permission(
            request.user,
            org_id,
            ResourceType.KNOWLEDGE_SOURCES,
            Permission.UPDATE,
        )

        indexing_data = IndexingService.validate_and_prepare_indexing(rag_id, rag_type, org_id)
        principal = pinned_principal_of_user(request.user)
        marker_fields = (
            "embedder_extra_headers",
            "llm_extra_headers",
            "embedder_connection",
            "llm_connection",
        )
        if principal is not None:
            # The header and connection markers resolve below by name, as a run's do when
            # it starts.
            assert_may_resolve_markers(
                principal=principal,
                names=set().union(
                    *(extract_secret_marker_names(indexing_data[field]) for field in marker_fields)
                ),
            )
        secret_resolver = SecretResolver()

        embedding_api_key_secret_id = indexing_data["embedder_api_key_secret_id"]
        embedding_api_key = secret_resolver.resolve_sealed(
            secret_id=embedding_api_key_secret_id,
            org_id=org_id,
        )

        llm_api_key_secret_id = indexing_data.get("llm_api_key_secret_id")
        if llm_api_key_secret_id is not None:
            llm_api_key = secret_resolver.resolve_sealed(
                secret_id=llm_api_key_secret_id,
                org_id=org_id,
            )
        else:
            llm_api_key = None

        embedding_extra_headers = secret_resolver.resolve_header_markers(
            headers=indexing_data["embedder_extra_headers"],
            org_id=org_id,
            context="EmbeddingConfig.extra_headers",
        )
        llm_extra_headers = secret_resolver.resolve_header_markers(
            headers=indexing_data["llm_extra_headers"],
            org_id=org_id,
            context="LLMConfig.extra_headers",
        )
        embedding_connection = secret_resolver.resolve_header_markers(
            headers=indexing_data["embedder_connection"],
            org_id=org_id,
            context="EmbeddingConfig.connection",
        )
        llm_connection = secret_resolver.resolve_header_markers(
            headers=indexing_data["llm_connection"],
            org_id=org_id,
            context="LLMConfig.connection",
        )

        with KnowledgeClient() as client:
            client.index(
                strategy=RAGStrategy(rag_type),
                rag_id=rag_id,
                document_ids=frozenset(document_config_ids),
                org_id=org_id,
                embedding_api_key=embedding_api_key,
                llm_api_key=llm_api_key,
                embedding_extra_headers=embedding_extra_headers,
                llm_extra_headers=llm_extra_headers,
                embedding_connection=embedding_connection,
                llm_connection=llm_connection,
                embedding_parameters=indexing_data["embedder_parameters"],
                llm_parameters=indexing_data["llm_parameters"],
                embedding_main_secret_argument=indexing_data["embedder_main_secret_argument"],
                llm_main_secret_argument=indexing_data["llm_main_secret_argument"],
            )
        record_rag_change(rag.base_rag_type.source_collection, changed=True)

        return Response(
            {
                "detail": "Indexing process accepted",
                "rag_id": rag_id,
                "rag_type": rag_type,
            },
            status=status.HTTP_202_ACCEPTED,
        )


class ProcessRagIndexingEstimateView(RagOrgLookupMixin, OrgScopedServiceViewSetMixin, APIView):
    """Read-only token and cost estimate for an indexing run, computed by knowledge_new.

    Takes the same body and needs the same permission as `ProcessRagIndexingView`, so
    the estimate is available to exactly the users who can start the indexing. A naive
    body may add `document_configs`: chunking settings the user has not saved yet, which
    are merged into the stored configs and validated, but never persisted.
    """

    # Chunking whole documents in memory is slower than the indexing hand-off call.
    _KNOWLEDGE_TIMEOUT_SECONDS = 60.0

    @extend_schema(
        request=ProcessRagIndexingEstimateSerializer, responses={200: OpenApiTypes.OBJECT}
    )
    @reads_only
    def post(self, request):
        serializer = ProcessRagIndexingEstimateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        rag_id = serializer.validated_data["rag_id"]
        rag_type = serializer.validated_data["rag_type"]
        document_config_ids = serializer.validated_data["document_config_ids"]
        document_configs = serializer.validated_data["document_configs"]

        model = self._RAG_MODELS[rag_type]
        # Enforces org scoping before the GraphRAG 400, so another org's RAG returns 404.
        self.get_in_active_org_or_404(model, rag_id, self._RAG_ORG_PATH)
        assert_org_permission(
            request.user,
            self.get_active_org_id(),
            ResourceType.KNOWLEDGE_SOURCES,
            Permission.UPDATE,
        )

        if rag_type == "graph":
            raise ValidationError(
                {"rag_type": ["Estimate is not available for GraphRAG."]},
                code="estimate_not_available",
            )

        try:
            chunking_overrides = NaiveRagService.resolve_effective_document_configs(
                rag_id, document_configs
            )
        except (ValidationError, InvalidChunkParametersException) as error:
            # The service names positions in `document_configs`, the body field they came from.
            raise ValidationError({"document_configs": error.detail}) from error

        with KnowledgeClient(timeout=self._KNOWLEDGE_TIMEOUT_SECONDS) as client:
            estimate = client.index_estimate(
                strategy=RAGStrategy(rag_type),
                rag_id=rag_id,
                document_ids=frozenset(document_config_ids),
                chunking_overrides=chunking_overrides,
            )

        return Response(estimate, status=status.HTTP_200_OK)


class CancelRagIndexingView(OrgScopedServiceViewSetMixin, APIView):
    _RAG_MODELS: ClassVar[dict] = {"naive": NaiveRag, "graph": GraphRag}
    _RAG_ORG_PATH = "base_rag_type__source_collection__org_id"

    @extend_schema(**CANCEL_RAG_INDEXING_DELETE)
    def delete(self, request, rag_type: str, rag_id: int):
        model = self._RAG_MODELS.get(rag_type)
        if model is None:
            raise ValidationError({"rag_type": [f"Unknown rag_type '{rag_type}'."]})
        rag = self.get_in_active_org_or_404(model, rag_id, self._RAG_ORG_PATH)
        assert_org_permission(
            request.user,
            self.get_active_org_id(),
            ResourceType.KNOWLEDGE_SOURCES,
            Permission.UPDATE,
        )
        cancelled = True
        try:
            with KnowledgeClient() as client:
                client.cancel(strategy=RAGStrategy(rag_type), rag_id=rag_id, operation="index")
        except ClientResourceNotFoundError:
            cancelled = False  # No indexing was running.
        record_rag_change(rag.base_rag_type.source_collection, changed=cancelled)
        return Response(status=status.HTTP_204_NO_CONTENT)
