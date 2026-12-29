"""The export jobs of the venvs and the custom libraries."""

from import_export.enums import EntityType
from import_export.transfer_jobs.export_definitions import (
    EnvelopeExportDefinition,
    in_org,
    register_export_definition,
)

from proxies.sandbox.models import SandboxCustomLibraryBinding, SandboxVenvBinding


def register_proxies_export_definitions() -> None:
    """Register the venv and custom-library export jobs; called from `ProxiesConfig.ready()`."""
    for definition in (
        # A venv's archive carries the custom libraries it installs.
        EnvelopeExportDefinition(
            entity_type=EntityType.VENV,
            model=SandboxVenvBinding,
            file_prefix="venv",
            plural_label="venvs",
            scope=in_org,
        ),
        EnvelopeExportDefinition(
            entity_type=EntityType.CUSTOM_LIBRARY,
            model=SandboxCustomLibraryBinding,
            file_prefix="custom_library",
            plural_label="custom libraries",
            scope=in_org,
        ),
    ):
        register_export_definition(definition.main_entity, definition)
