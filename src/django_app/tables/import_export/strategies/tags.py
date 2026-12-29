from ai_models.import_export.strategies.tags import BaseTagStrategy
from import_export.enums import EntityType
from rbac.models.enums import ResourceType

from tables.import_export.serializers.tags import GraphTagImportSerializer
from tables.models import GraphTag


class GraphTagStrategy(BaseTagStrategy):
    entity_type = EntityType.GRAPH_TAG
    resource_type = ResourceType.FLOWS
    serializer_class = GraphTagImportSerializer
    model_class = GraphTag
