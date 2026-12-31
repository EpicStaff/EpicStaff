from contextlib import contextmanager

from agents.models.agent_models import AgentDefinition
from ai_models.repository import CatalogRepository
from django.conf import settings
from django.core.validators import RegexValidator
from rbac.access.entity_permissions.registry import kind_for
from rbac.authorship import (
    RENDER_FOR_NO_PERSON_CONTEXT_KEY,
    AuthorStampingSerializerMixin,
    AuthorSummarySerializerMixin,
    LastEditFieldsSerializerMixin,
)
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_fields import (
    EntityPermissionRelatedField,
    _OwnerFollowingRelatedField,
)
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField, OrgScopedUniqueValidator
from rest_framework import serializers
from src.shared.realtime_voices import voice_ids
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES
from tables.models.secret_models import Secret
from tables.serializers.utils.reference_names import (
    ReferenceNamesSerializerMixin,
    _rendered_objects,
    _shown_id,
)
from tables.serializers.utils.soft_delete_fields import (
    ExcludeSoftDeleteFieldsMixin,
    KeptLinkPrimaryKeyRelatedField,
)
from tables.services.secrets import secret_resolver

from realtime.exceptions import TwilioUnavailableError
from realtime.models import (
    ConversationRecording,
    ElevenLabsRealtimeConfig,
    GeminiRealtimeConfig,
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
    RealtimeChannel,
    RealtimeSessionItem,
    TwilioChannel,
)
from realtime.services.twilio_service import (
    PhoneNumberClaimRefusal,
    TwilioNoAnswerError,
    TwilioPhoneNumberClaimError,
    TwilioService,
)
from realtime.services.webhook_reachability import twilio_voice_url_error

_PROVIDER_CONFIG_FIELDS = ("openai_config", "elevenlabs_config", "gemini_config")
_PROVIDER_LABELS = {"openai": "OpenAI", "elevenlabs": "ElevenLabs", "gemini": "Gemini"}
_MODEL_FIELD_LABELS = {
    "model_name": "Voice model",
    "transcription_model_name": "Transcription model",
}


class RealtimeAgentDefinitionSerializer(serializers.ModelSerializer):
    # Org isolation: only configs/agent definitions from the caller's active
    # org may be referenced.
    agent_definition = OrgScopedPrimaryKeyRelatedField(queryset=AgentDefinition.objects.all())
    # An empty voice means the provider's default voice. An ElevenLabs voice is a
    # free-form voice id; OpenAI and Gemini voices are checked in validate().
    voice = serializers.CharField(allow_blank=True, max_length=100, default="")
    language = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        validators=[
            RegexValidator(
                r"^[a-z]{2}$",
                message="Language must be a lowercase ISO-639-1 code, e.g. 'en'.",
            )
        ],
    )
    openai_config = OrgScopedPrimaryKeyRelatedField(
        queryset=OpenAIRealtimeConfig.objects.all(), required=False, allow_null=True
    )
    elevenlabs_config = OrgScopedPrimaryKeyRelatedField(
        queryset=ElevenLabsRealtimeConfig.objects.all(),
        required=False,
        allow_null=True,
    )
    gemini_config = OrgScopedPrimaryKeyRelatedField(
        queryset=GeminiRealtimeConfig.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = RealtimeAgentDefinition
        exclude = SOFT_DELETE_FIELD_NAMES

    def validate_language(self, value):
        return value or None

    # An empty wake word or stop word means "off"; storing it as null keeps one
    # representation for "off" that the realtime service checks.
    def validate_wake_word(self, value):
        return value or None

    def validate_stop_prompt(self, value):
        return value or None

    def validate(self, attrs):
        if self.instance is not None and "agent_definition" in attrs:
            new_agent_definition = attrs["agent_definition"]
            if new_agent_definition.pk != self.instance.pk:
                raise serializers.ValidationError(
                    {
                        "agent_definition": (
                            "agent_definition cannot be changed on an existing "
                            "RealtimeAgentDefinition; it is the record's own "
                            "identity (its primary key)."
                        )
                    }
                )

        openai_config = attrs.get("openai_config", getattr(self.instance, "openai_config", None))
        elevenlabs_config = attrs.get(
            "elevenlabs_config", getattr(self.instance, "elevenlabs_config", None)
        )
        gemini_config = attrs.get("gemini_config", getattr(self.instance, "gemini_config", None))

        set_count = sum(
            [
                openai_config is not None,
                elevenlabs_config is not None,
                gemini_config is not None,
            ]
        )

        if set_count > 1:
            raise serializers.ValidationError(
                "A RealtimeAgentDefinition may have at most one provider config "
                "set (openai_config, elevenlabs_config, or gemini_config)."
            )

        # Create and PUT always check the voice: the field default puts it in attrs.
        # A PATCH touching neither the voice nor a provider config does not re-check
        # the stored voice, which may predate this check (a Gemini definition holding
        # an OpenAI voice), so editing its other settings keeps working.
        if "voice" in attrs or any(field in attrs for field in _PROVIDER_CONFIG_FIELDS):
            voice = attrs.get("voice", getattr(self.instance, "voice", ""))
            if openai_config is not None:
                self._validate_catalog_voice(voice, "openai")
            elif gemini_config is not None:
                self._validate_catalog_voice(voice, "gemini")

        return attrs

    @staticmethod
    def _validate_catalog_voice(voice: str, provider: str) -> None:
        if voice and voice not in voice_ids(provider):
            raise serializers.ValidationError(
                {"voice": f'Voice "{voice}" is not available for {_PROVIDER_LABELS[provider]}.'}
            )


class RealtimeSessionItemSerializer(AuthorSummarySerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = RealtimeSessionItem
        fields = "__all__"


class RealtimeAgentChatSerializer(serializers.ModelSerializer):
    class Meta:
        model = RealtimeAgentChat
        fields = "__all__"


EMPTY_TRANSCRIPTION_MODEL_NAME_MESSAGE = (
    "Enter a transcription model name, or leave it unset to use the default model."
)


class VoiceModelsCheckMixin(serializers.Serializer):
    """Check of a voice config's models against the voice models of the model catalog.

    Covers `model_name` and, for OpenAI, `transcription_model_name`. A write checks each
    name against the server kind the save will store. The server kind is the provider
    itself when the effective `base_url` is unset (NULL or "", or the config has no such
    field), else the config's own OpenAI-compatible server; the effective `base_url` is
    the incoming value, else the stored one. The name is the incoming value; when the
    request leaves it out but sends `base_url`, the stored name is checked instead,
    because changing the server kind can turn a stored name into one the new server
    refuses.

    In order, the first matching rule decides:

    1. The name is not in the request, and neither is `base_url` or it is a CREATE:
       no check.
    2. The name is None: accepted, the realtime service uses its default model.
    3. UPDATE, the name equals the stored one and the server kind is unchanged: accepted,
       so a stored model that is no longer offered never blocks editing the rest of the
       config.
    4. The transcription model name is "": refused.
    5. Own server: any other name is accepted, that server may serve other models.
    6. The provider itself: only a model the catalog offers today is accepted.

    Each error is keyed by its field, and all of them are reported together. The check
    runs in `validate()` because it reads several fields.

    On read, `needs_review` and `review_reasons` name the stored models that are not
    offered; a config with its own server never needs review.

    Concrete serializers set `voice_provider`, a provider of the catalog's voice models.
    """

    voice_provider: str

    needs_review = serializers.SerializerMethodField()
    review_reasons = serializers.SerializerMethodField()

    def get_needs_review(self, config) -> bool:
        return bool(self.get_review_reasons(config))

    def get_review_reasons(self, config) -> list[str]:
        if getattr(config, "base_url", None):
            return []
        return [
            f"{_MODEL_FIELD_LABELS[field]} '{name}' is not available."
            for field, offered_names in self._offered_names().items()
            if (name := getattr(config, field)) and name not in offered_names
        ]

    def validate(self, attrs):
        attrs = super().validate(attrs)
        uses_own_server = bool(attrs.get("base_url", getattr(self.instance, "base_url", None)))
        errors = {}
        for field, offered_names in self._offered_names().items():
            if field in attrs:
                name = attrs[field]
            elif "base_url" in attrs and self.instance is not None:
                name = getattr(self.instance, field)
            else:
                continue
            if name is None or self._keeps_stored_model(field, name, uses_own_server):
                continue
            if field == "transcription_model_name" and not name:
                errors[field] = EMPTY_TRANSCRIPTION_MODEL_NAME_MESSAGE
            elif not uses_own_server and name not in offered_names:
                errors[field] = self._not_offered_message(field, name, offered_names)
        if errors:
            raise serializers.ValidationError(errors)
        return attrs

    def _offered_names(self) -> dict[str, tuple[str, ...]]:
        """Return the names the catalog offers today, by the config field that holds one."""
        offered = CatalogRepository.default().voice_models(self.voice_provider)
        names = {"model_name": offered.model_names}
        if "transcription_model_name" in self.fields:
            names["transcription_model_name"] = offered.transcription_model_names
        return names

    def _keeps_stored_model(self, field: str, name: str, uses_own_server: bool) -> bool:
        # An unset base_url is stored as NULL or "": both mean the provider itself.
        return (
            self.instance is not None
            and name == getattr(self.instance, field)
            and uses_own_server == bool(getattr(self.instance, "base_url", None))
        )

    def _not_offered_message(self, field: str, name: str, offered_names: tuple[str, ...]) -> str:
        problem = (
            "is not a transcription model a voice session supports"
            if field == "transcription_model_name"
            else f"is not an available {_PROVIDER_LABELS[self.voice_provider]} voice model"
        )
        return f"'{name}' {problem}. Choose one of: {', '.join(offered_names)}."


class OpenAIRealtimeConfigSerializer(
    ReferenceNamesSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    VoiceModelsCheckMixin,
    serializers.ModelSerializer,
):
    voice_provider = "openai"
    reference_name_fields = {
        "api_key_secret_id": "secret",
        "transcription_api_key_secret_id": "secret",
    }

    api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="api_key_secret",
        required=False,
        allow_null=True,
    )
    transcription_api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="transcription_api_key_secret",
        required=False,
        allow_null=True,
    )

    custom_name = serializers.CharField(
        max_length=250,
        validators=[
            OrgScopedUniqueValidator(
                queryset=OpenAIRealtimeConfig.objects.all(),
                message="An OpenAI realtime config with this name already exists.",
            )
        ],
    )

    class Meta:
        model = OpenAIRealtimeConfig
        fields = [
            "id",
            "custom_name",
            "api_key_secret_id",
            "model_name",
            "base_url",
            "transcription_model_name",
            "transcription_api_key_secret_id",
            "voice_recognition_prompt",
            "needs_review",
            "review_reasons",
            "org",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["org", "created_by", "created_at"]


class ElevenLabsRealtimeConfigSerializer(
    ReferenceNamesSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    VoiceModelsCheckMixin,
    serializers.ModelSerializer,
):
    voice_provider = "elevenlabs"
    reference_name_fields = {"api_key_secret_id": "secret"}

    api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="api_key_secret",
        required=False,
        allow_null=True,
    )

    custom_name = serializers.CharField(
        max_length=250,
        validators=[
            OrgScopedUniqueValidator(
                queryset=ElevenLabsRealtimeConfig.objects.all(),
                message="An ElevenLabs realtime config with this name already exists.",
            )
        ],
    )

    class Meta:
        model = ElevenLabsRealtimeConfig
        fields = [
            "id",
            "custom_name",
            "api_key_secret_id",
            "model_name",
            "language",
            "needs_review",
            "review_reasons",
            "org",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["org", "created_by", "created_at"]


class GeminiRealtimeConfigSerializer(
    ReferenceNamesSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    VoiceModelsCheckMixin,
    serializers.ModelSerializer,
):
    voice_provider = "gemini"
    reference_name_fields = {"api_key_secret_id": "secret"}

    api_key_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="api_key_secret",
        required=False,
        allow_null=True,
    )

    custom_name = serializers.CharField(
        max_length=250,
        validators=[
            OrgScopedUniqueValidator(
                queryset=GeminiRealtimeConfig.objects.all(),
                message="A Gemini realtime config with this name already exists.",
            )
        ],
    )

    class Meta:
        model = GeminiRealtimeConfig
        fields = [
            "id",
            "custom_name",
            "api_key_secret_id",
            "model_name",
            "voice_recognition_prompt",
            "needs_review",
            "review_reasons",
            "org",
            "created_by",
            "created_at",
        ]
        read_only_fields = ["org", "created_by", "created_at"]


class TwilioAuthTokenSecretSerializer(serializers.Serializer):
    """A client-supplied Twilio auth-token Secret id: one the caller may use.

    The lookup sends the token to Twilio, a use of the secret. A secret the caller cannot
    view, or of another org, is rejected exactly like an unknown one, so existence never
    leaks.
    """

    auth_token_secret_id = EntityPermissionRelatedField(kind="secret")


# The request field each refusal is reported on: the input the user has to fix.
_PHONE_NUMBER_CLAIM_REFUSAL_FIELDS = {
    PhoneNumberClaimRefusal.NOT_E164: "phone_number",
    PhoneNumberClaimRefusal.INVALID_ACCOUNT_SID: "account_sid",
    PhoneNumberClaimRefusal.NO_AUTH_TOKEN: "auth_token_secret_id",
    PhoneNumberClaimRefusal.AUTH_TOKEN_UNAVAILABLE: "auth_token_secret_id",
    PhoneNumberClaimRefusal.CREDENTIALS_REJECTED: "account_sid",
    PhoneNumberClaimRefusal.NOT_IN_ACCOUNT: "phone_number",
    PhoneNumberClaimRefusal.ALREADY_USED: "phone_number",
}


@contextmanager
def _phone_number_claim_error_as_field_error():
    try:
        yield
    except TwilioPhoneNumberClaimError as error:
        field = _PHONE_NUMBER_CLAIM_REFUSAL_FIELDS[error.reason]
        raise serializers.ValidationError({field: [str(error.detail)]}) from None
    except TwilioNoAnswerError as error:
        raise TwilioUnavailableError(str(error.detail)) from error


class TwilioChannelSerializer(ReferenceNamesSerializerMixin, serializers.ModelSerializer):
    """Writes a channel's Twilio settings; a new phone number must be in its Twilio account.

    The number is checked at save time, after the viewset's org, permission and secret
    Use checks, by `TwilioService.claim_phone_number`: it proves ownership before
    uniqueness, so a caller can't learn whether another org holds a number.
    """

    reference_name_fields = {"auth_token_secret_id": "secret"}

    auth_token_secret_id = KeptLinkPrimaryKeyRelatedField(
        queryset=Secret.all_objects.all(),
        source="auth_token_secret",
        required=True,
        allow_null=False,
    )
    voice_url = serializers.CharField(source="channel.voice_url", read_only=True, allow_null=True)
    voice_url_error = serializers.SerializerMethodField()

    class Meta:
        model = TwilioChannel
        fields = [
            "channel",
            "account_sid",
            "auth_token_secret_id",
            "phone_number",
            "voice_url",
            "voice_url_error",
        ]
        # No UniqueValidator from the live-number constraint: it would answer "taken"
        # before ownership is proven.
        extra_kwargs = {"phone_number": {"validators": []}}

    def get_voice_url_error(self, obj) -> str | None:
        return twilio_voice_url_error()

    def validate_phone_number(self, value):
        # A blank number is no number: "" would otherwise be one more unique live value.
        return value or None

    def create(self, validated_data):
        with _phone_number_claim_error_as_field_error(), self._claim_phone_number(validated_data):
            return super().create(validated_data)

    def update(self, instance, validated_data):
        with _phone_number_claim_error_as_field_error(), self._claim_phone_number(validated_data):
            return super().update(instance, validated_data)

    def _claim_phone_number(self, validated_data):
        # A partial update leaves out what it doesn't change: fall back to the stored values.
        instance = self.instance
        return TwilioService().claim_phone_number(
            channel=validated_data.get("channel", getattr(instance, "channel", None)),
            account_sid=validated_data.get("account_sid", getattr(instance, "account_sid", "")),
            auth_token_secret=validated_data.get(
                "auth_token_secret", getattr(instance, "auth_token_secret", None)
            ),
            phone_number=validated_data.get("phone_number"),
            current_phone_number=getattr(instance, "phone_number", None),
        )


class _TwilioChannelReadSerializer(serializers.ModelSerializer):
    """Read-only Twilio settings nested in a channel, with the address Twilio calls."""

    voice_url = serializers.CharField(source="channel.voice_url", read_only=True, allow_null=True)
    voice_url_error = serializers.SerializerMethodField()

    class Meta:
        model = TwilioChannel
        fields = [
            "channel",
            "account_sid",
            "auth_token_secret_id",
            "phone_number",
            "voice_url",
            "voice_url_error",
        ]

    def get_voice_url_error(self, obj) -> str | None:
        return twilio_voice_url_error()

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["auth_token_secret_id"] = _shown_id(
            self,
            kind_for("secret"),
            instance.auth_token_secret_id,
            lambda: (twilio.auth_token_secret_id for twilio in _rendered_objects(self) or []),
        )
        return data


class RealtimeChannelSerializer(
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    twilio = _TwilioChannelReadSerializer(read_only=True)
    # A channel answering as an agent follows it: an agent the caller cannot view is
    # refused like a missing one, and pointing the channel at an agent needs Edit on it.
    realtime_agent_definition = _OwnerFollowingRelatedField(
        queryset=RealtimeAgentDefinition.objects.all(),
        org_lookup="agent_definition__org_id",
        owner_kind="agent",
        owner_path="agent_definition",
        owner_action=Permission.UPDATE,
        required=False,
        allow_null=True,
    )

    class Meta:
        model = RealtimeChannel
        fields = "__all__"
        read_only_fields = ["org", "created_by", "created_at"]


class _TwilioChannelInternalSerializer(_TwilioChannelReadSerializer):
    """Internal-only variant of `_TwilioChannelReadSerializer` that includes `auth_token`.

    Used exclusively by `RealtimeChannelViewSet.lookup_by_token`, which is gated by
    `IsSystemApiKeyAuthenticated` (the trusted `realtime` service only,
    never a logged-in user AND never a self-issued `key_type=USER` API key). That
    caller needs `auth_token` to validate the `X-Twilio-Signature` header on inbound
    Twilio webhook requests. Do NOT reuse this serializer for any user-facing
    endpoint

    `TwilioChannel.auth_token` is now a Secret reference (`auth_token_secret`), so
    it is resolved and sealed with the transport key for the realtime service rather
    than read as a plain model attribute; a plain `ModelSerializer` field named
    "auth_token" would fail: the model no longer has that attribute.
    """

    auth_token = serializers.SerializerMethodField()

    class Meta(_TwilioChannelReadSerializer.Meta):
        fields = [*_TwilioChannelReadSerializer.Meta.fields, "auth_token"]

    def get_auth_token(self, obj) -> str | None:
        if obj.auth_token_secret_id is None:
            return None
        return secret_resolver.resolve_sealed(
            secret_id=obj.auth_token_secret_id,
            org_id=obj.channel.org_id,
            context="TwilioChannel.auth_token",
        )


class RealtimeChannelInternalSerializer(RealtimeChannelSerializer):
    """Internal-only variant of `RealtimeChannelSerializer` used by `lookup_by_token`.

    Nests `_TwilioChannelInternalSerializer` so the response includes `twilio.auth_token`.
    Only ever instantiated behind `IsSystemApiKeyAuthenticated` — see
    `RealtimeChannelViewSet.lookup_by_token`. Rendered without authorship, nested rows
    included: the realtime service never reads it, so no user ids, names or avatars are
    sent there and rendering queries no user or last edit.
    """

    twilio = _TwilioChannelInternalSerializer(read_only=True)

    class Meta(RealtimeChannelSerializer.Meta):
        fields = None
        exclude = ["created_by"]

    def __init__(self, *args, **kwargs):
        kwargs["context"] = {**kwargs.get("context", {}), RENDER_FOR_NO_PERSON_CONTEXT_KEY: True}
        super().__init__(*args, **kwargs)


def _has_wav_header(file) -> bool:
    file.seek(0)
    prefix = file.read(12)
    # Left at its start, as the upload handler hands it over, for whatever reads it next.
    file.seek(0)
    # A WAV file opens with b"RIFF", a 4-byte chunk size, then b"WAVE".
    return prefix[:4] == b"RIFF" and prefix[8:12] == b"WAVE"


class ConversationRecordingSerializer(serializers.ModelSerializer):
    # The realtime service, the only creator, knows its chat only by connection_key.
    connection_key = serializers.CharField(write_only=True)

    class Meta:
        model = ConversationRecording
        fields = "__all__"
        read_only_fields = ["rt_agent_chat", "file_size", "audio_format", "created_at"]

    def validate_file(self, file):
        """Accept only a WAV file of at most MAX_VOICE_RECORDING_SIZE bytes."""
        if file.size > settings.MAX_VOICE_RECORDING_SIZE:
            raise serializers.ValidationError(
                f"A recording may be at most {settings.MAX_VOICE_RECORDING_SIZE} bytes."
            )
        if not _has_wav_header(file):
            raise serializers.ValidationError("A recording must be a WAV file.")
        return file

    def validate(self, attrs):
        """Resolve connection_key to the recording's chat.

        Here, before saving: an unknown key found only at save time would leave the file
        written and no row to delete it.
        """
        connection_key = attrs.pop("connection_key")
        try:
            attrs["rt_agent_chat"] = RealtimeAgentChat.objects.get(connection_key=connection_key)
        except RealtimeAgentChat.DoesNotExist as error:
            raise serializers.ValidationError(
                {"connection_key": "No matching RealtimeAgentChat found"}
            ) from error
        return attrs


class InitRealtimeSerializer(serializers.Serializer):
    agent_definition_id = serializers.IntegerField(required=True)
    config = serializers.DictField(required=False, default=dict)
