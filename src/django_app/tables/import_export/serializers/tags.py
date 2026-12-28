from ai_models.import_export.serializers.tags import BaseTagImportSerializer

from tables.models import GraphTag


class GraphTagImportSerializer(BaseTagImportSerializer):
    class Meta(BaseTagImportSerializer.Meta):
        model = GraphTag
