from django.apps import AppConfig


class RealtimeAppConfig(AppConfig):
    """Realtime voice: provider configs, agent voice settings, chats, recordings, channels.

    Named `RealtimeAppConfig`, not `RealtimeConfig`: that was the name of a deprecated model.

    `tables` imports nothing from this app: every shared mechanism of `tables` learns
    about voice through the registrations in `ready()`, except the services' database
    grants, which name its tables in `tables/service_db_grants.py`.
    """

    default_auto_field = "django.db.models.BigAutoField"
    name = "realtime"
    label = "realtime"

    def ready(self):
        from src.shared.realtime_voices import load_realtime_voices

        # Imported for their side effects: they connect signal receivers. Both bind the
        # name `realtime`, which only the last one leaves unused.
        import realtime.services.channel_invalidation
        import realtime.signals  # noqa: F401

        # Read the voice catalog now, so an image missing it fails at start rather
        # than on the first voice request.
        load_realtime_voices()
        self._register()

    @staticmethod
    def _register() -> None:
        """Register the voice models with every shared mechanism of `tables`.

        Organization deletion, secret usage, the run walk and secret value changes must see
        the voice rows whenever they exist, so a secret a voice config uses is never taken
        for unused; the recycle bin, import/export, the import review and quickstart learn
        the voice models here too, and the realtime service singleton is created.

        Unconditional: `ready()` runs once per process, so a feature switch cannot be
        honoured here; whatever must depend on one is gated where it is called. With
        REALTIME_ENABLED off (`realtime_enabled`), the voice bins are not served by the
        bin API, an import and its review leave the voice configs out and
        quickstart creates none; organization deletion, secret usage, retention and
        plugin purges still see the voice rows.
        """
        from import_export.enums import EntityType
        from import_export.registry import entity_registry
        from import_export.services.inspect_service import register_review_projector
        from rbac.governance.organization_deletion import register_participant
        from tables.services.converter_service import ConverterService
        from tables.services.quickstart_service import register_quickstart_bundle_extension
        from tables.services.recycle_bin.registration import register_bin
        from tables.services.redis_service import RedisService
        from tables.services.run_resources import register_run_references
        from tables.services.secrets.usage_sources import register_usage_sources
        from tables.services.secrets.value_change_propagation import (
            register_value_change_listener,
        )

        from realtime.feature import realtime_enabled
        from realtime.import_export import (
            ElevenLabsRealtimeConfigStrategy,
            GeminiRealtimeConfigStrategy,
            OpenAIRealtimeConfigStrategy,
            review_elevenlabs_realtime_configs,
            review_gemini_realtime_configs,
            review_openai_realtime_configs,
        )
        from realtime.services.channel_invalidation import invalidate_channels_using_secret
        from realtime.services.organization_deletion import RealtimeOrganizationDeletion
        from realtime.services.quickstart import RealtimeQuickstartConfigs
        from realtime.services.realtime_service import RealtimeService
        from realtime.services.recycle_bin import (
            REALTIME_CHANNEL_BIN,
            REALTIME_CHANNEL_BIN_EMPTIES_AFTER,
            REALTIME_CHANNEL_BIN_PRESENTATION,
            REALTIME_CHANNEL_BIN_RESOURCE,
            VOICE_CONFIG_BINS,
        )
        from realtime.services.run_resources import (
            REALTIME_RUN_REFERENCES,
            REALTIME_RUN_START_MODELS,
        )
        from realtime.services.secret_use import REALTIME_USAGE_SOURCES

        register_participant(RealtimeOrganizationDeletion())
        register_usage_sources(*REALTIME_USAGE_SOURCES)
        register_run_references(REALTIME_RUN_REFERENCES, REALTIME_RUN_START_MODELS)
        register_value_change_listener(invalidate_channels_using_secret)
        register_bin(
            REALTIME_CHANNEL_BIN,
            REALTIME_CHANNEL_BIN_RESOURCE,
            REALTIME_CHANNEL_BIN_PRESENTATION,
            empties_after=REALTIME_CHANNEL_BIN_EMPTIES_AFTER,
            is_enabled=realtime_enabled,
        )
        for key, resource, presentation, empties_after in VOICE_CONFIG_BINS:
            register_bin(
                key,
                resource,
                presentation,
                empties_after=empties_after,
                is_enabled=realtime_enabled,
            )
        entity_registry.register(OpenAIRealtimeConfigStrategy(), is_enabled=realtime_enabled)
        entity_registry.register(ElevenLabsRealtimeConfigStrategy(), is_enabled=realtime_enabled)
        entity_registry.register(GeminiRealtimeConfigStrategy(), is_enabled=realtime_enabled)
        register_review_projector(EntityType.OPENAI_REALTIME_CONFIG, review_openai_realtime_configs)
        register_review_projector(
            EntityType.ELEVENLABS_REALTIME_CONFIG, review_elevenlabs_realtime_configs
        )
        register_review_projector(EntityType.GEMINI_REALTIME_CONFIG, review_gemini_realtime_configs)
        register_quickstart_bundle_extension(RealtimeQuickstartConfigs())
        RealtimeService(redis_service=RedisService(), converter_service=ConverterService())
