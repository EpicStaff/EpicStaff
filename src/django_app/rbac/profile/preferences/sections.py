"""The sections of a user's personal preferences: one serializer per section.

A section serializer is the single definition of its keys, their types, ranges and
defaults. `User.preferences` stores only the keys a user set; everything else reads as
the field's default.

Adding a section: write a `PreferenceSectionSerializer` subclass whose every field has a
`default`, then register it in `PREFERENCE_SECTIONS` under the name the URL and the
profile response use. `PATCH /api/profile/preferences/<name>/` and the `preferences`
of `GET /api/profile/` pick it up from there. Adding a key to a section needs no
migration. A field that holds the id of an organization's object is an
`OrgKeyedIdField`.
"""

from collections.abc import Mapping
from functools import cache
from zoneinfo import available_timezones

from agents.models import AgentDefinition
from ai_models.models import EmbeddingConfig, LLMConfig
from django.core.validators import MaxValueValidator, MinValueValidator
from drf_spectacular.utils import extend_schema_field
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

from rbac.models.org_scoped import OrgScopedModel
from rbac.scoping.fields import org_visible_queryset

# Zone names the IANA database kept only as aliases, mapped to the current name.
_RENAMED_TIMEZONES = {"Europe/Kiev": "Europe/Kyiv"}

EDGE_STYLE_ORTHOGONAL = "orthogonal"
EDGE_STYLE_ADAPTIVE_CURVE = "adaptive-curve"
EDGE_STYLES = (EDGE_STYLE_ORTHOGONAL, EDGE_STYLE_ADAPTIVE_CURVE)

ON_OPEN_FIT = "fit"
ON_OPEN_RESTORE = "restore"
ON_OPEN_CHOICES = (ON_OPEN_FIT, ON_OPEN_RESTORE)


@cache
def _known_timezones() -> frozenset[str]:
    return frozenset(available_timezones())


class TimezoneField(serializers.CharField):
    """An IANA zone name, or null for "follow the browser"."""

    default_error_messages = {
        "unknown_timezone": 'Unknown timezone "{value}". Use an IANA name such as Europe/Kyiv.',
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("allow_null", True)
        kwargs.setdefault("default", None)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        value = _RENAMED_TIMEZONES.get(value, value)
        if value not in _known_timezones():
            self.fail("unknown_timezone", value=value)
        return value


@extend_schema_field(
    {
        "type": "object",
        "additionalProperties": {"type": "integer"},
        "description": "The chosen object's id in each organization, keyed by organization id.",
    }
)
class OrgKeyedIdField(serializers.Field):
    """The id of an organization's object, kept per organization: `{"<org_id>": <id>}`.

    Preferences follow the user across organizations, so a bare id would be read in an
    organization it does not belong to. A write changes only the active organization's
    entry: the client's entries for other organizations are ignored and the stored ones
    are kept. A missing or null entry for the active organization removes it.

    Reads from the serializer context a resolver of the active organization
    (`resolve_organization_id`) and the section as stored (`stored_section`). The resolver
    is called only here, so a request whose body has no organization-keyed field never
    checks the organization it names. It returns the organization id once the caller's
    membership is checked, or None when the request names no organization, and raises the
    membership error when the caller may not act in the organization it names.
    """

    default_error_messages = {
        "not_a_dict": 'Expected an object of ids keyed by organization id, got "{input_type}".',
        "incorrect_type": "Incorrect type. Expected an integer id, received {data_type}.",
        "does_not_exist": 'Invalid pk "{pk_value}" - object does not exist.',
        "organization_required": "Choosing this needs an active organization.",
    }

    def __init__(self, model: type[OrgScopedModel], **kwargs):
        kwargs.setdefault("default", dict)
        self.model = model
        super().__init__(**kwargs)

    def to_representation(self, value):
        return dict(value)

    def to_internal_value(self, data):
        if not isinstance(data, Mapping):
            self.fail("not_a_dict", input_type=type(data).__name__)
        organization_id = self.context["resolve_organization_id"]()
        if organization_id is None:
            self.fail("organization_required")
        organization_key = str(organization_id)
        stored = self.context.get("stored_section", {}).get(self.field_name, {})
        value = {key: object_id for key, object_id in stored.items() if key != organization_key}
        object_id = data.get(organization_key)
        if object_id is None:
            return value
        if isinstance(object_id, bool) or not isinstance(object_id, int):
            self.fail("incorrect_type", data_type=type(object_id).__name__)
        if not org_visible_queryset(self.model, organization_id).filter(pk=object_id).exists():
            self.fail("does_not_exist", pk_value=object_id)
        return {**value, organization_key: object_id}


class PreferenceSectionSerializer(serializers.Serializer):
    """A section of preferences. Rejects keys it does not define instead of dropping them."""

    default_error_messages = {"unknown_key": "Unknown preference."}

    def to_internal_value(self, data):
        if isinstance(data, Mapping):
            unknown_keys = sorted(str(key) for key in data if key not in self.fields)
            if unknown_keys:
                raise serializers.ValidationError(
                    {key: [self.error_messages["unknown_key"]] for key in unknown_keys}
                )
        return super().to_internal_value(data)


class GeneralPreferencesSerializer(PreferenceSectionSerializer):
    display_timezone = TimezoneField(
        help_text="Zone every date is shown in. null follows the browser's zone."
    )
    default_timezone = TimezoneField(
        help_text="Zone a new schedule trigger opens with. null follows the browser's zone."
    )


class FlowEditorPreferencesSerializer(PreferenceSectionSerializer):
    arrow_colors = serializers.BooleanField(default=True)
    show_inputs_outputs = serializers.BooleanField(default=False)
    edge_style = serializers.ChoiceField(choices=EDGE_STYLES, default=EDGE_STYLE_ORTHOGONAL)
    always_show_node_numbers = serializers.BooleanField(default=False)
    highlight_unused_nodes = serializers.BooleanField(default=False)
    show_minimap = serializers.BooleanField(default=True)
    on_open = serializers.ChoiceField(
        choices=ON_OPEN_CHOICES,
        default=ON_OPEN_FIT,
        help_text="fit shows the whole flow; restore returns to the last viewport.",
    )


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


def _agent_definition_limit(field_name: str) -> serializers.IntegerField:
    """An optional int checked by the same validators as the agent field it prefills."""
    model_field = AgentDefinition._meta.get_field(field_name)
    return serializers.IntegerField(
        allow_null=True,
        default=None,
        validators=list(model_field.validators),
        help_text=f"{model_field.help_text} Null uses the app default.",
    )


class AgentsPreferencesSerializer(PreferenceSectionSerializer):
    """Values a new agent opens with. Null uses the app default."""

    max_iter = _agent_definition_limit("max_iter")
    max_execution_time = _agent_definition_limit("max_execution_time")
    max_tool_calls = _agent_definition_limit("max_tool_calls")
    tool_timeout = _agent_definition_limit("tool_timeout")
    max_retry_limit = _agent_definition_limit("max_retry_limit")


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


PREFERENCE_SECTIONS: dict[str, type[PreferenceSectionSerializer]] = {
    "general": GeneralPreferencesSerializer,
    "flow_editor": FlowEditorPreferencesSerializer,
    "ai": AiPreferencesSerializer,
    "agents": AgentsPreferencesSerializer,
    "knowledge": KnowledgePreferencesSerializer,
    "voice": VoicePreferencesSerializer,
    "code": CodePreferencesSerializer,
}
