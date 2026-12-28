from rest_framework import serializers

from ai_models.models import EmbeddingModelTag, LLMConfigTag, LLMModelTag


class BaseTagImportSerializer(serializers.ModelSerializer):
    class Meta:
        abstract = True
        model = None
        fields = "__all__"


class LLMModelTagImportSerializer(BaseTagImportSerializer):
    class Meta(BaseTagImportSerializer.Meta):
        model = LLMModelTag


class EmbeddingModelTagImportSerializer(BaseTagImportSerializer):
    class Meta(BaseTagImportSerializer.Meta):
        model = EmbeddingModelTag


class LLMConfigTagImportSerializer(BaseTagImportSerializer):
    class Meta(BaseTagImportSerializer.Meta):
        model = LLMConfigTag
