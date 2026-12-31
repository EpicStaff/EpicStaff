import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404
from src.shared.models import RealtimeAgentChatData
from tables.exceptions import ConfigInRecycleBinError
from tables.services.converter_service import ConverterService
from tables.services.redis_service import RedisService
from tables.services.secrets import secret_resolver
from utils.logger import logger
from utils.singleton_meta import SingletonMeta

from realtime.models import (
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from realtime.services.chat_converter import RealtimeChatConverter

# `config` (from `InitRealtimeSerializer.config`, a bare `DictField`) is
# client-supplied, and only the keys below are applied onto the already
# validated `RealtimeAgentChatData`; anything else is dropped and logged.
#
# `input_audio_format` / `output_audio_format` are the only overrides a real
# caller sends: the Twilio bridge's `_voice_stream_handler`
# (src/realtime/api/main.py) switches the session to g711_ulaw. Which Secret
# supplies the realtime API key comes only from the agent's realtime config, so
# a request can never name another one, and run admission sees every secret the
# session uses.
_ALLOWED_CONFIG_OVERRIDE_KEYS = frozenset({"input_audio_format", "output_audio_format"})

# Keyed by `RealtimeAgentDefinition.provider_name`.
_VOICE_CONFIG_KINDS = {
    "openai": "OpenAI voice",
    "elevenlabs": "ElevenLabs voice",
    "gemini": "Gemini voice",
}


def _apply_config_overrides(rt_agent_chat_data, config: dict) -> None:
    """Apply only whitelisted `config` overrides onto `rt_agent_chat_data`.

    Any key outside `_ALLOWED_CONFIG_OVERRIDE_KEYS` is ignored rather than
    `setattr`'d -- see the whitelist comment above for why.
    """
    for key, value in config.items():
        if key not in _ALLOWED_CONFIG_OVERRIDE_KEYS:
            logger.warning(
                "init_realtime: ignoring non-whitelisted config override key "
                "'{}' for connection_key={} -- if this is a legitimate new "
                "override, add it to _ALLOWED_CONFIG_OVERRIDE_KEYS.",
                key,
                rt_agent_chat_data.connection_key,
            )
            continue
        if hasattr(rt_agent_chat_data, key):
            setattr(rt_agent_chat_data, key, value)


class RealtimeService(metaclass=SingletonMeta):
    def __init__(
        self,
        redis_service: RedisService,
        converter_service: ConverterService,
    ) -> None:
        self.redis_service = redis_service
        self.chat_converter = RealtimeChatConverter(converter_service)

    def get_rt_agent_definition(self, agent_definition_id: int) -> RealtimeAgentDefinition:
        rt_agent_definition = get_object_or_404(
            RealtimeAgentDefinition.objects.select_related(
                "openai_config",
                "elevenlabs_config",
                "gemini_config",
            ),
            pk=agent_definition_id,
        )
        self.validate_rt_agent_definition(rt_agent_definition)
        return rt_agent_definition

    def validate_rt_agent_definition(self, rt_agent_definition: RealtimeAgentDefinition):
        voice_config = rt_agent_definition.active_provider_config
        if voice_config is None:
            raise ValidationError(
                f"RealtimeAgentDefinition ID {rt_agent_definition.pk} has no "
                "provider config set. Assign an openai_config, "
                "elevenlabs_config, or gemini_config."
            )
        if not voice_config.active:
            raise ConfigInRecycleBinError(
                _VOICE_CONFIG_KINDS[rt_agent_definition.provider_name], voice_config.custom_name
            )

    def generate_connection_key(self):
        return str(uuid.uuid4())

    def create_rt_agent_definition_chat(
        self, rt_agent_definition: RealtimeAgentDefinition
    ) -> RealtimeAgentChat:
        connection_key = self.generate_connection_key()

        # RealtimeAgentDefinition carries its own language/voice_recognition_prompt
        # fields — snapshot those directly, only falling back to the config's own
        # value when the definition doesn't set one.
        chat_kwargs = {
            "rt_agent_definition": rt_agent_definition,
            "wake_word": rt_agent_definition.wake_word,
            "stop_prompt": rt_agent_definition.stop_prompt,
            "voice": rt_agent_definition.voice,
            "language": rt_agent_definition.language,
            "voice_recognition_prompt": rt_agent_definition.voice_recognition_prompt,
            "connection_key": connection_key,
        }

        if rt_agent_definition.openai_config:
            chat_kwargs.update(
                openai_config=rt_agent_definition.openai_config,
                input_audio_format="pcm16",
                output_audio_format="pcm16",
            )
        elif rt_agent_definition.elevenlabs_config:
            cfg = rt_agent_definition.elevenlabs_config
            chat_kwargs.update(
                elevenlabs_config=cfg,
                language=rt_agent_definition.language or cfg.language,
            )
        elif rt_agent_definition.gemini_config:
            chat_kwargs.update(gemini_config=rt_agent_definition.gemini_config)

        return RealtimeAgentChat.objects.create(**chat_kwargs)

    def init_realtime_agent_definition(
        self,
        *,
        agent_definition_id: int,
        config: dict,
        org_id: int,
        user_id: int | None = None,
    ) -> str:
        rt_agent_definition = self.get_rt_agent_definition(agent_definition_id=agent_definition_id)
        # A chat the conversion refuses (its LLM or embedder can't be used) leaves no row.
        with transaction.atomic():
            rt_agent_chat = self.create_rt_agent_definition_chat(rt_agent_definition)
            rt_agent_chat_data = self.chat_converter.convert(
                rt_agent_chat=rt_agent_chat, user_id=user_id
            )
        # Override with provided config (whitelisted keys only, see
        # _apply_config_overrides)
        _apply_config_overrides(rt_agent_chat_data, config)

        self.publish_realtime_agent_chat(
            rt_agent_chat_data=rt_agent_chat_data,
            org_id=org_id,
        )
        return rt_agent_chat_data.connection_key

    def publish_realtime_agent_chat(
        self, *, rt_agent_chat_data: RealtimeAgentChatData, org_id: int
    ) -> None:
        """Publish the chat to the `realtime` service, with every secret sealed for transport."""
        resolved = secret_resolver.resolve_payload(payload=rt_agent_chat_data, org_id=org_id)
        # Temporary diagnostic checkpoint (visibility only, no behavior
        # change) for the live org_id-null investigation: confirms whether
        # `org_id` is still present on the object at the exact instant it's
        # about to be published, immediately before it crosses into JSON /
        # Redis. `org_id` alone is safe to log (not a secret).
        logger.info(
            "publish_realtime_agent_chat: connection_key={} resolved.org_id={}",
            resolved.connection_key,
            resolved.org_id,
        )
        self.redis_service.redis_client.publish(
            settings.REALTIME_AGENTS_SCHEMA_CHANNEL, resolved.model_dump_json()
        )
        logger.info("Sent realtime agent chat to: realtime_agents:schema.")
