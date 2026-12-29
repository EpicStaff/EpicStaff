import sys

from django.apps import AppConfig


class AIModelsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "ai_models"

    def ready(self):
        self._register_import_export()

        # Elect a single owner across web-server workers to run the daily
        # litellm model-cost refresh when LITELLM_MODEL_COST_REFRESH_ENABLED is on;
        # skip during migrate/makemigrations/tests.
        argv0 = sys.argv[0] if sys.argv else ""
        is_web_server = (
            "runserver" in sys.argv
            or "gunicorn" in argv0
            or "uvicorn" in argv0
            or "daphne" in argv0
        )
        if is_web_server:
            from ai_models.utils.litellm_model_info import start_litellm_refresh_if_owner

            start_litellm_refresh_if_owner()

    @staticmethod
    def _register_import_export() -> None:
        """Register the import/export strategies and import exclusion of the models and configs."""
        from import_export.hooks import register_import_exclusion
        from import_export.registry import entity_registry

        from ai_models.import_export.provider_availability import (
            leave_out_models_of_missing_providers,
        )
        from ai_models.import_export.review_projectors import (
            register_ai_models_review_projectors,
        )
        from ai_models.import_export.strategies import configs, llm_models, tags

        entity_registry.register(llm_models.LLMModelStrategy())
        entity_registry.register(llm_models.EmbeddingModelStrategy())
        entity_registry.register(configs.LLMConfigStrategy())
        entity_registry.register(configs.EmbeddingConfigStrategy())
        entity_registry.register(configs.DecisionConfigStrategy())
        entity_registry.register(tags.LLMConfigTagStrategy())
        entity_registry.register(tags.LLMModelTagStrategy())
        entity_registry.register(tags.EmbeddingModelTagStrategy())
        register_import_exclusion(leave_out_models_of_missing_providers)
        register_ai_models_review_projectors()
