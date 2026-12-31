"""Import and export of the provider voice configs, registered from `RealtimeAppConfig.ready()`."""

from ai_models.import_export.strategies.configs import BaseCustomNamedConfigStrategy
from import_export.enums import EntityType
from rest_framework import serializers
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin

from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
)
from realtime.services.secret_use import check_openai_realtime_config_write


# The serializers below keep created_at out of the export, as LLMConfig does: the import
# never writes it (it is auto_now_add), so exporting it would only carry the source
# config's creation time into the file.
class OpenAIRealtimeConfigImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    """Secrets never travel through import/export -- same convention as
    BaseConfigImportSerializer's `exclude = [..., "api_key_secret"]` for
    LLMConfig/EmbeddingConfig. The imported config lands with no key; the
    destination org's admin must assign one after import."""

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
    secret_use_check = staticmethod(check_openai_realtime_config_write)


class ElevenLabsRealtimeConfigStrategy(BaseCustomNamedConfigStrategy):
    entity_type = EntityType.ELEVENLABS_REALTIME_CONFIG
    config_model = ElevenLabsRealtimeConfig
    serializer_class = ElevenLabsRealtimeConfigImportSerializer


class GeminiRealtimeConfigStrategy(BaseCustomNamedConfigStrategy):
    entity_type = EntityType.GEMINI_REALTIME_CONFIG
    config_model = GeminiRealtimeConfig
    serializer_class = GeminiRealtimeConfigImportSerializer


def _has_text(value) -> bool:
    return value is not None and str(value).strip() != ""


# A config's names come from the untrusted file; the dialog types them as text.
def _optional_text(value) -> str | None:
    return None if value is None else str(value)


def review_openai_realtime_configs(configs: list, data: dict, *, org_id: int | None = None) -> list:
    """List the OpenAI voice configs of an import file that name a `base_url`.

    The config imports with no API key, but a key attached later goes to this base_url
    with no destination check, so the host must be visible at import.
    """
    items = []
    for file_index, config in enumerate(configs):
        if not isinstance(config, dict):
            continue
        base_url = config.get("base_url")
        if not _has_text(base_url):
            continue
        items.append(
            {
                "kind": "openai_realtime_config",
                "file_index": file_index,
                "name": _optional_text(config.get("custom_name")),
                "model_name": _optional_text(config.get("model_name")),
                "base_url": str(base_url),
            }
        )
    return items
