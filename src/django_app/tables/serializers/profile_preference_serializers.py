"""The preference sections built on tables' models and rules: ai, knowledge, voice and code.

They are registered with rbac's preference section registry from `TablesConfig.ready()`,
so rbac serves them without importing tables. The registry, the section base class and
the other sections are in `rbac.profile.preferences.sections`.
"""

from ai_models.models import EmbeddingConfig, LLMConfig
from django.core.validators import MaxValueValidator, MinValueValidator
from drf_spectacular.utils import extend_schema_field
from rbac.profile.preferences.sections import OrgKeyedIdField, PreferenceSectionSerializer
from rest_framework import serializers
from tables.constants.knowledge_constants import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    MAX_CHUNK_OVERLAP,
    MAX_CHUNK_SIZE,
    MIN_CHUNK_OVERLAP,
    MIN_CHUNK_SIZE,
    SEARCH_LIMIT_MAX,
    SEARCH_LIMIT_MIN,
    SIMILARITY_THRESHOLD_MAX,
    SIMILARITY_THRESHOLD_MIN,
    UNIVERSAL_STRATEGIES,
)
from tables.models.mcp_models import McpTool
from tables.models.realtime_models import RealtimeAgentDefinition, RealtimeProvider
from tables.services.knowledge_services.chunking_rules import max_chunk_overlap
from tables.validators.finite_number_validator import validate_finite_number
from tables.validators.language_code_validator import validate_iso_639_1_language


def _optional_float(
    *, min_value: float, max_value: float, help_text: str
) -> serializers.FloatField:
    return serializers.FloatField(
        allow_null=True,
        default=None,
        min_value=min_value,
        max_value=max_value,
        # A NaN passes every range comparison, and DRF parses the string "nan".
        validators=[validate_finite_number],
        help_text=f"{help_text} Null uses the app default.",
    )


class AiPreferencesSerializer(PreferenceSectionSerializer):
    """Values a new agent's LLM and a new LLM config open with.

    The temperature, max_tokens and top_p ranges are those of the same settings in
    `ai_models/data/parameter_registry.yaml`, before provider overrides. The timeout
    range mirrors the LLM config dialog's timeout limits, because the registry does not
    describe the config's own timeout.
    """

    agent_llm_config_id = OrgKeyedIdField(
        LLMConfig, help_text="The LLM config a new agent opens with, per organization."
    )
    agent_fallback_llm_config_id = OrgKeyedIdField(
        LLMConfig,
        help_text="The fallback LLM config a new agent opens with, per organization.",
    )
    temperature = _optional_float(min_value=0.0, max_value=2.0, help_text="Temperature.")
    max_tokens = serializers.IntegerField(
        allow_null=True,
        default=None,
        min_value=500,
        max_value=2_147_483_647,
        help_text="Max tokens. Null uses the app default.",
    )
    top_p = _optional_float(min_value=0.01, max_value=1.0, help_text="Top P.")
    timeout = _optional_float(min_value=1.0, max_value=600.0, help_text="Timeout in seconds.")


def _optional_int(*, min_value: int, max_value: int, help_text: str) -> serializers.IntegerField:
    return serializers.IntegerField(
        allow_null=True,
        default=None,
        min_value=min_value,
        max_value=max_value,
        help_text=f"{help_text} Null uses the app default.",
    )


class KnowledgePreferencesSerializer(PreferenceSectionSerializer):
    """Values a new knowledge collection's naive RAG and search settings open with.

    The ranges are those the naive RAG document configs and search configs accept. A
    change of the chunk size or overlap must leave the overlap at most half of the size
    (`max_chunk_overlap`), compared as they will be used: a key the request leaves out
    keeps its stored value, and null stands for the app default.
    """

    chunk_strategy = serializers.ChoiceField(
        choices=sorted(UNIVERSAL_STRATEGIES),
        allow_null=True,
        default=None,
        help_text="Chunking strategy of new document configs. Null uses the app default.",
    )
    chunk_size = _optional_int(
        min_value=MIN_CHUNK_SIZE, max_value=MAX_CHUNK_SIZE, help_text="Chunk size."
    )
    chunk_overlap = _optional_int(
        min_value=MIN_CHUNK_OVERLAP, max_value=MAX_CHUNK_OVERLAP, help_text="Chunk overlap."
    )
    search_limit = _optional_int(
        min_value=SEARCH_LIMIT_MIN,
        max_value=SEARCH_LIMIT_MAX,
        help_text="Number of chunks a search returns.",
    )
    similarity_threshold = _optional_float(
        min_value=SIMILARITY_THRESHOLD_MIN,
        max_value=SIMILARITY_THRESHOLD_MAX,
        help_text="Similarity threshold of a search.",
    )
    embedder_id = OrgKeyedIdField(
        EmbeddingConfig, help_text="The embedder a new naive RAG opens with, per organization."
    )

    def validate(self, attrs):
        if "chunk_size" not in attrs and "chunk_overlap" not in attrs:
            return attrs
        chunk_size = self._effective_value(attrs, "chunk_size", DEFAULT_CHUNK_SIZE)
        chunk_overlap = self._effective_value(attrs, "chunk_overlap", DEFAULT_CHUNK_OVERLAP)
        if chunk_overlap <= max_chunk_overlap(chunk_size):
            return attrs
        # The error goes on the key the request changes, the overlap when it changes both.
        if "chunk_overlap" in attrs:
            raise serializers.ValidationError(
                {"chunk_overlap": [f"Must be at most half of the chunk size ({chunk_size})."]}
            )
        message = (
            f"Too small for the chunk overlap ({chunk_overlap}): the overlap must be "
            "at most half of the chunk size."
        )
        raise serializers.ValidationError({"chunk_size": [message]})

    def _effective_value(self, attrs: dict, name: str, app_default: int) -> int:
        if name in attrs:
            value = attrs[name]
        else:
            value = self.context.get("stored_section", {}).get(name)
        return app_default if value is None else value


_VOICE_MAX_LENGTH = RealtimeAgentDefinition._meta.get_field("voice").max_length
_STOP_PROMPT_MAX_LENGTH = RealtimeAgentDefinition._meta.get_field("stop_prompt").max_length


@extend_schema_field(
    {
        "type": "object",
        "properties": {
            provider: {"type": "string", "minLength": 1, "maxLength": _VOICE_MAX_LENGTH}
            for provider in RealtimeProvider.values
        },
        "additionalProperties": False,
    }
)
class VoiceByProviderField(serializers.DictField):
    """A voice per realtime provider: `{"<provider>": "<voice>"}`.

    A write replaces the whole stored dict, so a provider left out of it loses its voice.
    """

    default_error_messages = {
        "unknown_provider": "Unknown provider. Use one of: {providers}.",
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("default", dict)
        kwargs["child"] = serializers.CharField(max_length=_VOICE_MAX_LENGTH)
        super().__init__(**kwargs)

    def run_child_validation(self, data):
        # Runs after DictField's dict-type check. Unknown providers are reported together
        # with the known providers' voice errors, so one response lists every problem.
        message = self.error_messages["unknown_provider"].format(
            providers=", ".join(RealtimeProvider.values)
        )
        errors = {key: [message] for key in sorted(data) if key not in RealtimeProvider.values}
        known_voices = {key: value for key, value in data.items() if key in RealtimeProvider.values}
        try:
            voices = super().run_child_validation(known_voices)
        except serializers.ValidationError as error:
            errors.update(error.detail)
        if errors:
            raise serializers.ValidationError(errors)
        return voices


class VoicePreferencesSerializer(PreferenceSectionSerializer):
    """Values a new realtime agent opens with. Null uses the app default.

    The limits are those of the same `RealtimeAgentDefinition` fields, so a value saved
    here is one the realtime agent accepts.
    """

    provider = serializers.ChoiceField(
        choices=RealtimeProvider.choices,
        allow_null=True,
        default=None,
        help_text="Realtime provider of a new agent. Null uses the app default.",
    )
    voice_by_provider = VoiceByProviderField(
        help_text=(
            "Voice of a new agent for each provider. A PATCH replaces the whole object; "
            "a provider left out has no voice."
        )
    )
    language = serializers.CharField(
        allow_null=True,
        default=None,
        validators=[validate_iso_639_1_language],
        help_text="ISO-639-1 code, lowercase. Null uses the app default.",
    )
    stop_prompt = serializers.CharField(
        allow_null=True,
        default=None,
        max_length=_STOP_PROMPT_MAX_LENGTH,
        help_text="Phrase that stops the agent. Null uses the app default.",
    )


# The model's code field is unbounded; this caps what every profile response carries.
_PYTHON_TEMPLATE_MAX_LENGTH = 20_000


def _mcp_tool_limit(field_name: str, help_text: str) -> serializers.IntegerField:
    """An optional whole number of seconds, checked like the MCP tool field it prefills."""
    model_field = McpTool._meta.get_field(field_name)
    return serializers.IntegerField(
        allow_null=True,
        default=None,
        # Only the range: the model's finite-number check would overflow on a huge integer.
        validators=[
            validator
            for validator in model_field.validators
            if isinstance(validator, (MinValueValidator, MaxValueValidator))
        ],
        help_text=f"{help_text} Null uses the app default.",
    )


class CodePreferencesSerializer(PreferenceSectionSerializer):
    """Values a new Python node and a new MCP tool open with. Null uses the app default.

    The template is not checked to be valid Python. The MCP limits are those of the same
    `McpTool` fields, narrowed to whole seconds.
    """

    python_template = serializers.CharField(
        allow_null=True,
        default=None,
        max_length=_PYTHON_TEMPLATE_MAX_LENGTH,
        # Code keeps its indentation and final newline exactly as written.
        trim_whitespace=False,
        help_text="Code a new Python node opens with. Null uses the app default.",
    )
    mcp_timeout = _mcp_tool_limit("timeout", "Request timeout of a new MCP tool, in seconds.")
    mcp_init_timeout = _mcp_tool_limit(
        "init_timeout", "Session initialization timeout of a new MCP tool, in seconds."
    )

    def validate_python_template(self, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise serializers.ValidationError("This field may not be blank.")
        return value
