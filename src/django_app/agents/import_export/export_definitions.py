"""The export job of the agent definitions."""

from import_export.enums import EntityType
from import_export.transfer_jobs.export_definitions import (
    EnvelopeExportDefinition,
    TransferLane,
    in_org,
    register_export_definition,
)

from agents.models import AgentDefinition


def register_agents_export_definitions() -> None:
    """Register the export job of the agent definitions; called from `AgentsConfig.ready()`."""
    definition = EnvelopeExportDefinition(
        entity_type=EntityType.AGENT_DEFINITION,
        model=AgentDefinition,
        file_prefix="agent",
        plural_label="agents",
        scope=in_org,
        lane=TransferLane.HEAVY,
        carries_knowledge_flag=True,
    )
    register_export_definition(definition.main_entity, definition)
