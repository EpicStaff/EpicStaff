"""Where this app's models reference a Secret: the secrets:USE checks of their writes and
their usage sources, registered into `tables.services.secrets`.

The checks follow the contract of `tables.services.secrets.secret_use_checks`.
"""

from tables.services.secrets.secret_use_checks import (
    check_secret_reference,
    referenced_secret_ids_after_write,
    refuse_destination_change_by_principal,
)
from tables.services.secrets.secret_use_service import SecretActor, secret_use_service
from tables.services.secrets.usage_sources import (
    CATEGORY_CHANNELS,
    CATEGORY_LLM_CONFIGS,
    RBAC_LLM_CONFIGS,
    UsageSource,
)

from realtime.models import (
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    TwilioChannel,
)

RESOURCE_TYPE_OPENAI_REALTIME_CONFIG = "openai_realtime_config"
RESOURCE_TYPE_OPENAI_REALTIME_TRANSCRIPTION_CONFIG = "openai_realtime_transcription_config"
RESOURCE_TYPE_ELEVENLABS_REALTIME_CONFIG = "elevenlabs_realtime_config"
RESOURCE_TYPE_GEMINI_REALTIME_CONFIG = "gemini_realtime_config"
RESOURCE_TYPE_TWILIO_CHANNEL = "twilio_channel"

RBAC_VOICE = "voice"

#: The secret fields of an OpenAIRealtimeConfig. Both keys are sent to the config's one
#: `base_url`, so a key moved from one field to the other reaches nothing new.
_OPENAI_REALTIME_SECRET_ATTRIBUTES = ("api_key_secret", "transcription_api_key_secret")


def check_openai_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate an OpenAIRealtimeConfig write: its two API-key secrets and its `base_url`.

    The realtime service sends the realtime key and the transcription key to the
    config's `base_url` alike, so either one makes the `base_url` a destination
    of a secret. A pinned-org principal never sets the `base_url`, key or not: people
    may add their own key to the config later.
    """
    current_base_url = instance.base_url if instance is not None else None
    incoming_base_url = data.get("base_url", current_base_url)
    refuse_destination_change_by_principal(
        actor, {"base_url": (current_base_url, incoming_base_url)}
    )

    with secret_use_service.one_write(actor):
        for attribute in _OPENAI_REALTIME_SECRET_ATTRIBUTES:
            check_secret_reference(
                actor,
                instance,
                data,
                attribute=attribute,
                same_destination_attributes=_OPENAI_REALTIME_SECRET_ATTRIBUTES,
            )
        secret_use_service.check_destination(
            actor,
            field_path=("base_url",),
            secret_ids=referenced_secret_ids_after_write(
                instance, data, *_OPENAI_REALTIME_SECRET_ATTRIBUTES
            ),
            current=current_base_url,
            incoming=incoming_base_url,
        )


def check_elevenlabs_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of an ElevenLabsRealtimeConfig's API-key secret.

    The config has no destination field: the realtime service always calls ElevenLabs.
    """
    with secret_use_service.one_write(actor):
        check_secret_reference(actor, instance, data, attribute="api_key_secret")


def check_gemini_realtime_config_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a GeminiRealtimeConfig's API-key secret.

    The config has no destination field: the realtime service always calls Gemini.
    """
    with secret_use_service.one_write(actor):
        check_secret_reference(actor, instance, data, attribute="api_key_secret")


def check_twilio_channel_write(actor: SecretActor | None, instance, data: dict) -> None:
    """Gate a change of a TwilioChannel's auth-token secret.

    The channel has no destination field: the stored token verifies the signature of
    Twilio's inbound requests and is sent only to Twilio's API (webhook setup and the
    phone-number ownership check, also run when another channel claims its number or
    when it is restored), whose host is a constant.
    """
    with secret_use_service.one_write(actor):
        check_secret_reference(actor, instance, data, attribute="auth_token_secret")


REALTIME_USAGE_SOURCES: tuple[UsageSource, ...] = (
    UsageSource(
        model=OpenAIRealtimeConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_OPENAI_REALTIME_CONFIG,
    ),
    UsageSource(
        model=OpenAIRealtimeConfig,
        secret_path="transcription_api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_OPENAI_REALTIME_TRANSCRIPTION_CONFIG,
    ),
    UsageSource(
        model=ElevenLabsRealtimeConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_ELEVENLABS_REALTIME_CONFIG,
    ),
    UsageSource(
        model=GeminiRealtimeConfig,
        secret_path="api_key_secret_id",
        category=CATEGORY_LLM_CONFIGS,
        org_path="org_id",
        name_field="custom_name",
        rbac_resource_types=frozenset({RBAC_LLM_CONFIGS}),
        resource_type=RESOURCE_TYPE_GEMINI_REALTIME_CONFIG,
    ),
    UsageSource(
        model=TwilioChannel,
        secret_path="auth_token_secret_id",
        category=CATEGORY_CHANNELS,
        org_path="channel__org_id",
        name_field="channel__name",
        id_field="channel_id",
        rbac_resource_types=frozenset({RBAC_VOICE}),
        resource_type=RESOURCE_TYPE_TWILIO_CHANNEL,
    ),
)
