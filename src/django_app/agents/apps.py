from django.apps import AppConfig


class AgentsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "agents"

    def ready(self):
        from import_export.hooks import register_export_exclusion
        from import_export.registry import entity_registry

        from agents.import_export.export_definitions import register_agents_export_definitions
        from agents.import_export.import_job_routes import register_agents_import_job_routes
        from agents.import_export.strategies.agent_definition import AgentDefinitionStrategy
        from agents.import_export.strategies.surface import (
            SurfaceStrategy,
            exclude_surface_of_excluded_owner,
        )

        entity_registry.register(SurfaceStrategy())
        entity_registry.register(AgentDefinitionStrategy())
        register_agents_export_definitions()
        register_agents_import_job_routes()
        register_export_exclusion(exclude_surface_of_excluded_owner)
