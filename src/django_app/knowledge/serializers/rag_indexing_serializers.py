from rest_framework import serializers

from knowledge.serializers.naive_rag_serializers import DocumentConfigEstimateOverrideSerializer


class ProcessDocumentChunkingSerializer(serializers.Serializer):
    document_id = serializers.IntegerField(required=True)


class ProcessCollectionEmbeddingSerializer(serializers.Serializer):
    collection_id = serializers.IntegerField(required=True)


class ProcessRagIndexingSerializer(serializers.Serializer):
    """
    Serializer for RAG indexing endpoint
    Business logic is in IndexingService
    """

    rag_id = serializers.IntegerField(required=True, min_value=1)
    rag_type = serializers.ChoiceField(required=True, choices=["naive", "graph"])
    document_config_ids = serializers.ListField(child=serializers.IntegerField(min_value=1))


class ProcessRagIndexingEstimateSerializer(ProcessRagIndexingSerializer):
    """Estimate request: the indexing body plus optional unsaved per-document chunking settings."""

    document_configs = DocumentConfigEstimateOverrideSerializer(
        many=True, required=False, default=list
    )

    def validate_document_configs(self, document_configs):
        config_ids = [item["document_config_id"] for item in document_configs]
        if len(config_ids) != len(set(config_ids)):
            raise serializers.ValidationError("document_config_id must be unique.")
        return document_configs

    def validate(self, attrs):
        extra_ids = {item["document_config_id"] for item in attrs["document_configs"]} - set(
            attrs["document_config_ids"]
        )
        if extra_ids:
            raise serializers.ValidationError(
                {
                    "document_configs": (
                        f"document_config_id not in document_config_ids: {sorted(extra_ids)}"
                    )
                }
            )
        return attrs
