"""Input serializers for the search settings of a Knowledge Retriever node.

They stay in `tables` with the node's search config models; the bounds they check come
from `knowledge.constants`, shared with the collection endpoints.
"""

from knowledge.constants import (
    COMMUNITY_LEVEL_MAX,
    COMMUNITY_LEVEL_MIN,
    CONVERSATION_HISTORY_MAX_TURNS_MAX,
    CONVERSATION_HISTORY_MAX_TURNS_MIN,
    DRIFT_CONCURRENCY_MAX,
    DRIFT_CONCURRENCY_MIN,
    DRIFT_K_FOLLOWUPS_MAX,
    DRIFT_K_FOLLOWUPS_MIN,
    DRIFT_N_DEPTH_MAX,
    DRIFT_N_DEPTH_MIN,
    DYNAMIC_SEARCH_NUM_REPEATS_MAX,
    DYNAMIC_SEARCH_NUM_REPEATS_MIN,
    DYNAMIC_SEARCH_THRESHOLD_MAX,
    DYNAMIC_SEARCH_THRESHOLD_MIN,
    LOCAL_SEARCH_N_MAX,
    LOCAL_SEARCH_N_MIN,
    MAX_TOKEN_FIELD_VALUE,
    MIN_OPTIONAL_TOKEN_FIELD_VALUE,
    MIN_TOKEN_FIELD_VALUE,
    PRIMER_FOLDS_MAX,
    PRIMER_FOLDS_MIN,
    PROPORTION_MAX,
    PROPORTION_MIN,
    RESPONSE_MAX_LENGTH_MAX,
    RESPONSE_MAX_LENGTH_MIN,
    SEARCH_LIMIT_MAX,
    SEARCH_LIMIT_MIN,
    SEARCH_PROMPT_MAX_LENGTH,
    SIMILARITY_THRESHOLD_MAX,
    SIMILARITY_THRESHOLD_MIN,
    TEMPERATURE_MAX,
    TEMPERATURE_MIN,
    TOP_K_MAX,
    TOP_K_MIN,
    TOP_P_MAX,
    TOP_P_MIN,
)
from rest_framework import serializers
from tables.validators.finite_number_validator import validate_finite_number
from tables.validators.search_config_validator import validate_proportion_sum


class NaiveSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for naive RAG search config."""

    search_limit = serializers.IntegerField(
        required=False,
        min_value=SEARCH_LIMIT_MIN,
        max_value=SEARCH_LIMIT_MAX,
        help_text=f"Number of chunks to retrieve ({SEARCH_LIMIT_MIN}-{SEARCH_LIMIT_MAX})",
    )
    similarity_threshold = serializers.FloatField(
        required=False,
        min_value=SIMILARITY_THRESHOLD_MIN,
        max_value=SIMILARITY_THRESHOLD_MAX,
        help_text="Similarity threshold for search (0.0-1.0)",
        validators=[validate_finite_number],
    )
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )


class GraphBasicSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for graph RAG basic search config."""

    prompt = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        max_length=SEARCH_PROMPT_MAX_LENGTH,
        help_text="Custom basic search prompt",
    )
    k = serializers.IntegerField(
        required=False,
        min_value=TOP_K_MIN,
        max_value=TOP_K_MAX,
        help_text=f"Number of text units to include ({TOP_K_MIN}-{TOP_K_MAX})",
    )
    max_context_tokens = serializers.IntegerField(
        required=False,
        min_value=MIN_TOKEN_FIELD_VALUE,
        max_value=MAX_TOKEN_FIELD_VALUE,
        help_text=f"Maximum context tokens ({MIN_TOKEN_FIELD_VALUE}-{MAX_TOKEN_FIELD_VALUE})",
    )
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )


class GraphLocalSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for graph RAG local search config."""

    prompt = serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        max_length=SEARCH_PROMPT_MAX_LENGTH,
        help_text="Custom local search prompt",
    )
    text_unit_prop = serializers.FloatField(
        required=False,
        min_value=PROPORTION_MIN,
        max_value=PROPORTION_MAX,
        help_text="Text unit proportion (0.0-1.0)",
        validators=[validate_finite_number],
    )
    community_prop = serializers.FloatField(
        required=False,
        min_value=PROPORTION_MIN,
        max_value=PROPORTION_MAX,
        help_text="Community proportion (0.0-1.0)",
        validators=[validate_finite_number],
    )
    conversation_history_max_turns = serializers.IntegerField(
        required=False,
        min_value=CONVERSATION_HISTORY_MAX_TURNS_MIN,
        max_value=CONVERSATION_HISTORY_MAX_TURNS_MAX,
        help_text=(
            "Max conversation history turns "
            f"({CONVERSATION_HISTORY_MAX_TURNS_MIN}-{CONVERSATION_HISTORY_MAX_TURNS_MAX})"
        ),
    )
    top_k_entities = serializers.IntegerField(
        required=False,
        min_value=TOP_K_MIN,
        max_value=TOP_K_MAX,
        help_text=f"Top K entities ({TOP_K_MIN}-{TOP_K_MAX})",
    )
    top_k_relationships = serializers.IntegerField(
        required=False,
        min_value=TOP_K_MIN,
        max_value=TOP_K_MAX,
        help_text=f"Top K relationships ({TOP_K_MIN}-{TOP_K_MAX})",
    )
    max_context_tokens = serializers.IntegerField(
        required=False,
        min_value=MIN_TOKEN_FIELD_VALUE,
        max_value=MAX_TOKEN_FIELD_VALUE,
        help_text=f"Maximum context tokens ({MIN_TOKEN_FIELD_VALUE}-{MAX_TOKEN_FIELD_VALUE})",
    )
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    def validate(self, attrs):
        validate_proportion_sum(attrs, "text_unit_prop", "community_prop")
        return attrs


def _prompt_field():
    return serializers.CharField(
        required=False,
        allow_null=True,
        allow_blank=True,
        max_length=SEARCH_PROMPT_MAX_LENGTH,
    )


def _token_field():
    return serializers.IntegerField(
        required=False, min_value=MIN_TOKEN_FIELD_VALUE, max_value=MAX_TOKEN_FIELD_VALUE
    )


def _optional_token_field():
    return serializers.IntegerField(
        required=False,
        allow_null=True,
        min_value=MIN_OPTIONAL_TOKEN_FIELD_VALUE,
        max_value=MAX_TOKEN_FIELD_VALUE,
    )


def _bounded_integer_field(minimum, maximum):
    return serializers.IntegerField(required=False, min_value=minimum, max_value=maximum)


def _bounded_float_field(minimum, maximum):
    return serializers.FloatField(
        required=False,
        min_value=minimum,
        max_value=maximum,
        validators=[validate_finite_number],
    )


class GraphGlobalSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for graph RAG global search config."""

    map_prompt = _prompt_field()
    reduce_prompt = _prompt_field()
    knowledge_prompt = _prompt_field()
    max_context_tokens = _token_field()
    data_max_tokens = _token_field()
    map_max_length = _bounded_integer_field(RESPONSE_MAX_LENGTH_MIN, RESPONSE_MAX_LENGTH_MAX)
    reduce_max_length = _bounded_integer_field(RESPONSE_MAX_LENGTH_MIN, RESPONSE_MAX_LENGTH_MAX)
    dynamic_community_selection = serializers.BooleanField(required=False)
    dynamic_search_threshold = _bounded_integer_field(
        DYNAMIC_SEARCH_THRESHOLD_MIN, DYNAMIC_SEARCH_THRESHOLD_MAX
    )
    dynamic_search_keep_parent = serializers.BooleanField(required=False)
    dynamic_search_num_repeats = _bounded_integer_field(
        DYNAMIC_SEARCH_NUM_REPEATS_MIN, DYNAMIC_SEARCH_NUM_REPEATS_MAX
    )
    dynamic_search_use_summary = serializers.BooleanField(required=False)
    dynamic_search_max_level = _bounded_integer_field(COMMUNITY_LEVEL_MIN, COMMUNITY_LEVEL_MAX)
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )


class GraphDriftSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for graph RAG drift search config."""

    prompt = _prompt_field()
    reduce_prompt = _prompt_field()
    data_max_tokens = _token_field()
    reduce_max_tokens = _optional_token_field()
    reduce_temperature = _bounded_float_field(TEMPERATURE_MIN, TEMPERATURE_MAX)
    reduce_max_completion_tokens = _optional_token_field()
    concurrency = _bounded_integer_field(DRIFT_CONCURRENCY_MIN, DRIFT_CONCURRENCY_MAX)
    drift_k_followups = _bounded_integer_field(DRIFT_K_FOLLOWUPS_MIN, DRIFT_K_FOLLOWUPS_MAX)
    primer_folds = _bounded_integer_field(PRIMER_FOLDS_MIN, PRIMER_FOLDS_MAX)
    primer_llm_max_tokens = _token_field()
    n_depth = _bounded_integer_field(DRIFT_N_DEPTH_MIN, DRIFT_N_DEPTH_MAX)
    community_level = _bounded_integer_field(COMMUNITY_LEVEL_MIN, COMMUNITY_LEVEL_MAX)
    local_search_text_unit_prop = _bounded_float_field(PROPORTION_MIN, PROPORTION_MAX)
    local_search_community_prop = _bounded_float_field(PROPORTION_MIN, PROPORTION_MAX)
    local_search_top_k_mapped_entities = _bounded_integer_field(TOP_K_MIN, TOP_K_MAX)
    local_search_top_k_relationships = _bounded_integer_field(TOP_K_MIN, TOP_K_MAX)
    local_search_max_data_tokens = _token_field()
    local_search_temperature = _bounded_float_field(TEMPERATURE_MIN, TEMPERATURE_MAX)
    local_search_top_p = _bounded_float_field(TOP_P_MIN, TOP_P_MAX)
    local_search_n = _bounded_integer_field(LOCAL_SEARCH_N_MIN, LOCAL_SEARCH_N_MAX)
    local_search_llm_max_gen_tokens = _optional_token_field()
    local_search_llm_max_gen_completion_tokens = _optional_token_field()
    is_suggested = serializers.BooleanField(
        required=False,
        help_text="Whether these values came from parameter suggestion.",
    )

    def validate(self, attrs):
        validate_proportion_sum(attrs, "local_search_text_unit_prop", "local_search_community_prop")
        return attrs


class GraphSearchConfigInputSerializer(serializers.Serializer):
    """Input serializer for graph RAG search config wrapper."""

    search_method = serializers.ChoiceField(
        choices=["basic", "local", "global", "drift"],
        required=False,
        allow_null=True,
        help_text="Active search method",
    )
    basic = GraphBasicSearchConfigInputSerializer(
        required=False,
        help_text="Basic search configuration",
    )
    local = GraphLocalSearchConfigInputSerializer(
        required=False,
        help_text="Local search configuration",
    )
    global_ = GraphGlobalSearchConfigInputSerializer(
        required=False,
        help_text="Global search configuration",
    )
    drift = GraphDriftSearchConfigInputSerializer(
        required=False,
        help_text="Drift search configuration",
    )

    def get_fields(self):
        fields = super().get_fields()
        fields["global"] = fields.pop("global_")
        return fields


class NestedSearchConfigSerializer(serializers.Serializer):
    """
    Nested search config serializer
    Handles multiple RAG types: {"naive": {...}, "graph": {...}}

    Uses get_fields() for lazy imports to avoid circular dependencies
    """

    def get_fields(self):
        fields = super().get_fields()
        fields["naive"] = NaiveSearchConfigInputSerializer(
            required=False, help_text="Naive RAG search config"
        )
        fields["graph"] = GraphSearchConfigInputSerializer(
            required=False, help_text="Graph RAG search config"
        )
        return fields

    def validate(self, attrs):
        """Ensure at least one RAG type is provided."""
        if not attrs:
            raise serializers.ValidationError(
                "At least one RAG type must be provided (e.g., 'naive', 'graph')"
            )
        return attrs
