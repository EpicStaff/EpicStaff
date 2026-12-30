from django.apps import AppConfig


class ProxiesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "proxies"

    def ready(self):
        from import_export.hooks import register_export_post_processor
        from import_export.registry import entity_registry
        from rbac.governance.organization_deletion import register_participant

        from proxies.import_export.export_definitions import register_proxies_export_definitions
        from proxies.import_export.strategies.custom_library import (
            CustomLibraryStrategy,
            bundle_custom_libraries,
        )
        from proxies.import_export.strategies.venv import VenvStrategy
        from proxies.sandbox.organization_deletion import SandboxOrganizationDeletion

        # The sandbox keeps an organization's venvs and custom libraries outside this database.
        register_participant(SandboxOrganizationDeletion())
        entity_registry.register(CustomLibraryStrategy())
        entity_registry.register(VenvStrategy())
        register_proxies_export_definitions()
        register_export_post_processor(bundle_custom_libraries)
