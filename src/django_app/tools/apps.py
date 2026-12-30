from django.apps import AppConfig


class ToolsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tools"

    def ready(self):
        from import_export.hooks import register_composite_main_entity
        from import_export.registry import entity_registry

        from tools.import_export.constants import TOOL_ENTITY_TYPES, TOOLS_MAIN_ENTITY
        from tools.import_export.export_definitions import register_tools_export_definitions
        from tools.import_export.review_projectors import register_tools_review_projectors
        from tools.import_export.strategies.mcp_tools import McpToolStrategy
        from tools.import_export.strategies.python_tools import PythonCodeToolStrategy

        entity_registry.register(PythonCodeToolStrategy())
        entity_registry.register(McpToolStrategy())
        register_tools_export_definitions()
        register_tools_review_projectors()
        register_composite_main_entity(
            TOOLS_MAIN_ENTITY, tuple(TOOL_ENTITY_TYPES.values()), display_name="tools"
        )
