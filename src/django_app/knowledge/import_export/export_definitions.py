"""The export job of the knowledge collections."""

from import_export.enums import EntityType
from import_export.transfer_jobs.export_definitions import (
    EnvelopeExportDefinition,
    TransferLane,
    in_org,
    register_export_definition,
)

from knowledge.models import SourceCollection


def register_knowledge_export_definitions() -> None:
    """Register the export job of the collections; called from `KnowledgeConfig.ready()`."""
    definition = EnvelopeExportDefinition(
        entity_type=EntityType.SOURCE_COLLECTION,
        model=SourceCollection,
        file_prefix="knowledge",
        plural_label="knowledge collections",
        scope=in_org,
        lane=TransferLane.HEAVY,
    )
    register_export_definition(definition.main_entity, definition)
