"""Import and export of the provider voice configs, registered from `RealtimeAppConfig.ready()`."""

from ai_models.import_export.review_projectors import model_config_review_item
from ai_models.import_export.strategies.configs import BaseCustomNamedConfigStrategy
from import_export.enums import EntityType
from rest_framework import serializers
from tables.import_export.secret_names import names_used_when_created
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from realtime.services.secret_use import (
    check_elevenlabs_realtime_config_write,
    check_gemini_realtime_config_write,
    check_openai_realtime_config_write,
)


# The serializers below keep created_at out of the export, as LLMConfig does: the import
# never writes it (it is auto_now_add), so exporting it would only carry the source
# config's creation time into the file. They exclude the keys' secrets: the strategies add
# the secrets' names, as for every model config (`LinkedSecretsStrategy`).
class OpenAIRealtimeConfigImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    class Meta:
        model = OpenAIRealtimeConfig
        exclude = [
            "created_by",
            "created_at",
            "api_key_secret",
            "transcription_api_key_secret",
        ]


class ElevenLabsRealtimeConfigImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    class Meta:
        model = ElevenLabsRealtimeConfig
        exclude = ["created_by", "created_at", "api_key_secret"]


class GeminiRealtimeConfigImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    class Meta:
        model = GeminiRealtimeConfig
        exclude = ["created_by", "created_at", "api_key_secret"]


class OpenAIRealtimeConfigStrategy(BaseCustomNamedConfigStrategy):
    entity_type = EntityType.OPENAI_REALTIME_CONFIG
    config_model = OpenAIRealtimeConfig
    serializer_class = OpenAIRealtimeConfigImportSerializer
    linked_secret_fields = ("api_key_secret", "transcription_api_key_secret")
    secret_use_check = staticmethod(check_openai_realtime_config_write)


class ElevenLabsRealtimeConfigStrategy(BaseCustomNamedConfigStrategy):
    entity_type = EntityType.ELEVENLABS_REALTIME_CONFIG
    config_model = ElevenLabsRealtimeConfig
    serializer_class = ElevenLabsRealtimeConfigImportSerializer
    secret_use_check = staticmethod(check_elevenlabs_realtime_config_write)


class GeminiRealtimeConfigStrategy(BaseCustomNamedConfigStrategy):
    entity_type = EntityType.GEMINI_REALTIME_CONFIG
    config_model = GeminiRealtimeConfig
    serializer_class = GeminiRealtimeConfigImportSerializer
    secret_use_check = staticmethod(check_gemini_realtime_config_write)


def _has_text(value) -> bool:
    return value is not None and str(value).strip() != ""


# A config's names come from the untrusted file; the dialog types them as text.
def _optional_text(value) -> str | None:
    return None if value is None else str(value)


def review_openai_realtime_configs(configs: list, data: dict, *, org_id: int | None = None) -> list:
    """List the OpenAI voice configs of an import file that name a `base_url` or a secret.

    The config's keys, those the file names and those attached later, go to this base_url,
    so the host must be visible at import.
    """
    items = []
    for file_index, config in enumerate(configs):
        if not isinstance(config, dict):
            continue
        base_url = config.get("base_url")
        secret_names = names_used_when_created(EntityType.OPENAI_REALTIME_CONFIG, config)
        if not _has_text(base_url) and not secret_names:
            continue
        items.append(
            {
                "kind": "openai_realtime_config",
                "file_index": file_index,
                "name": _optional_text(config.get("custom_name")),
                "model_name": _optional_text(config.get("model_name")),
                "base_url": str(base_url) if _has_text(base_url) else None,
                "secret_names": secret_names,
            }
        )
    return items


def review_elevenlabs_realtime_configs(
    configs: list, data: dict, *, org_id: int | None = None
) -> list:
    """List the ElevenLabs voice configs of an import file that name a secret."""
    return _review_fixed_host_configs(
        "elevenlabs_realtime_config",
        EntityType.ELEVENLABS_REALTIME_CONFIG,
        configs,
        provider_name="elevenlabs",
    )


def review_gemini_realtime_configs(configs: list, data: dict, *, org_id: int | None = None) -> list:
    """List the Gemini voice configs of an import file that name a secret."""
    return _review_fixed_host_configs(
        "gemini_realtime_config",
        EntityType.GEMINI_REALTIME_CONFIG,
        configs,
        provider_name="gemini",
    )


def _review_fixed_host_configs(
    kind: str, entity_type: EntityType, configs: list, *, provider_name: str
) -> list:
    """List the voice configs that name a secret; their requests always go to the provider."""
    items = [
        model_config_review_item(
            kind,
            entity_type,
            file_index,
            config,
            provider_name=provider_name,
            model_name=config.get("model_name"),
        )
        for file_index, config in enumerate(configs)
        if isinstance(config, dict)
    ]
    return [item for item in items if item is not None]
