from __future__ import annotations

from collections.abc import Mapping

from rbac.access.entity_permissions.registry import _FILE_KIND_CODE
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_fields import (
    EntityPermissionRelatedField,
    _OwnerFollowingRelatedField,
    _saved_row_and_path_to,
)
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from rest_framework.fields import empty
from tables.constants.knowledge_constants import (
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
from tables.models.label_models import Label
from tables.serializers.utils.reference_names import (
    ReferenceNamesSerializerMixin,
    _RequestReferences,
    _values_at,
)
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.file_access_entries import is_normalized_path
from tables.services.machine_file_access.rows import _validated_rows_of
from tables.services.machine_file_access.surface_rows import _assert_surface_rows_may_be_set
from tables.validators.finite_number_validator import validate_finite_number
from tables.validators.search_config_validator import validate_proportion_sum

from agents.models.agent_models import SurfacePlace
from agents.models.surface_models import (
    StorageAccess,
    Surface,
    SurfaceGraphBasicSearchConfig,
    SurfaceGraphDriftSearchConfig,
    SurfaceGraphGlobalSearchConfig,
    SurfaceGraphLocalSearchConfig,
    SurfaceKnowledge,
    SurfaceMcpTool,
    SurfaceNaiveSearchConfig,
    SurfacePythonTool,
    SurfaceStorageItem,
    ToolMode,
)
from agents.services.surface_service import SurfaceService
from agents.validators.surface_validator import SurfaceValidator


class _HiddenStorageFileReadsAsNullMixin:
    """A file access row reads its `storage_file` as null for a reader who cannot view the file.

    Its path stays in `reference_names` (spec 6.4). Judged with the names of every row
    rendered next to it (`ReferenceNamesSerializerMixin`), so a list asks once. A render
    no person reads (no request, change detection) keeps the id.
    """

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if (
            data.get("storage_file") is not None
            and self._renders_for_a_person()
            and not _is_viewable(self._referenced_item(instance, "storage_file"))
        ):
            data["storage_file"] = None
        return data


def _is_viewable(reference) -> bool:
    # A file that is no live item of the organization is not shown either.
    return reference is not None and reference.viewable


class SurfacePythonToolReadSerializer(ReferenceNamesSerializerMixin, serializers.ModelSerializer):
    reference_name_fields = {"python_tool": "python_tool"}

    class Meta:
        model = SurfacePythonTool
        fields = ["id", "python_tool", "mode", "name", "description", "settings"]
        read_only_fields = fields


class SurfaceMcpToolReadSerializer(ReferenceNamesSerializerMixin, serializers.ModelSerializer):
    reference_name_fields = {"mcp_tool": "mcp_tool"}

    class Meta:
        model = SurfaceMcpTool
        fields = ["mcp_tool", "mode"]
        read_only_fields = fields


class SurfaceStorageItemReadSerializer(
    _HiddenStorageFileReadsAsNullMixin, ReferenceNamesSerializerMixin, serializers.ModelSerializer
):
    reference_name_fields = {"storage_file": "file"}

    class Meta:
        model = SurfaceStorageItem
        fields = ["storage_file", "can_list", "can_view", "can_edit", "can_delete"]
        read_only_fields = fields


class SurfaceNaiveSearchConfigReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurfaceNaiveSearchConfig
        fields = ["search_limit", "similarity_threshold", "is_suggested"]


class SurfaceGraphBasicSearchConfigReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurfaceGraphBasicSearchConfig
        fields = ["prompt", "k", "max_context_tokens", "is_suggested"]


class SurfaceGraphLocalSearchConfigReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurfaceGraphLocalSearchConfig
        fields = [
            "prompt",
            "text_unit_prop",
            "community_prop",
            "conversation_history_max_turns",
            "top_k_entities",
            "top_k_relationships",
            "max_context_tokens",
            "is_suggested",
        ]


class SurfaceGraphGlobalSearchConfigReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurfaceGraphGlobalSearchConfig
        fields = [
            "map_prompt",
            "reduce_prompt",
            "knowledge_prompt",
            "max_context_tokens",
            "data_max_tokens",
            "map_max_length",
            "reduce_max_length",
            "dynamic_community_selection",
            "dynamic_search_threshold",
            "dynamic_search_keep_parent",
            "dynamic_search_num_repeats",
            "dynamic_search_use_summary",
            "dynamic_search_max_level",
            "is_suggested",
        ]


class SurfaceGraphDriftSearchConfigReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = SurfaceGraphDriftSearchConfig
        fields = [
            "prompt",
            "reduce_prompt",
            "data_max_tokens",
            "reduce_max_tokens",
            "reduce_temperature",
            "reduce_max_completion_tokens",
            "concurrency",
            "drift_k_followups",
            "primer_folds",
            "primer_llm_max_tokens",
            "n_depth",
            "community_level",
            "local_search_text_unit_prop",
            "local_search_community_prop",
            "local_search_top_k_mapped_entities",
            "local_search_top_k_relationships",
            "local_search_max_data_tokens",
            "local_search_temperature",
            "local_search_top_p",
            "local_search_n",
            "local_search_llm_max_gen_tokens",
            "local_search_llm_max_gen_completion_tokens",
            "is_suggested",
        ]


class SurfaceKnowledgeReadSerializer(ReferenceNamesSerializerMixin, serializers.ModelSerializer):
    reference_name_fields = {"collection": "knowledge_source"}

    naive_search_config = SurfaceNaiveSearchConfigReadSerializer(read_only=True)
    graph_basic_search_config = SurfaceGraphBasicSearchConfigReadSerializer(read_only=True)
    graph_local_search_config = SurfaceGraphLocalSearchConfigReadSerializer(read_only=True)
    graph_global_search_config = SurfaceGraphGlobalSearchConfigReadSerializer(read_only=True)
    graph_drift_search_config = SurfaceGraphDriftSearchConfigReadSerializer(read_only=True)

    class Meta:
        model = SurfaceKnowledge
        fields = [
            "collection",
            "naive_search_config",
            "graph_basic_search_config",
            "graph_local_search_config",
            "graph_global_search_config",
            "graph_drift_search_config",
        ]
        read_only_fields = fields


class SurfacePythonToolWriteSerializer(serializers.Serializer):
    # Present for a connection the surface already has, absent for a new one.
    id = serializers.IntegerField(required=False)
    python_tool = EntityPermissionRelatedField(kind="python_tool")
    mode = serializers.ChoiceField(choices=ToolMode.choices)
    name = serializers.CharField(max_length=255, required=False, allow_blank=True, default="")
    description = serializers.CharField(required=False, allow_blank=True, default="")
    settings = serializers.DictField(required=False, default=dict)


class SurfaceMcpToolWriteSerializer(serializers.Serializer):
    mcp_tool = EntityPermissionRelatedField(kind="mcp_tool")
    mode = serializers.ChoiceField(choices=ToolMode.choices)


def _storage_file_pk(item):
    """The integer pk named by a raw storage item, or None when it is not a plain id."""
    if not isinstance(item, Mapping):
        return None
    raw_pk = item.get("storage_file")
    if isinstance(raw_pk, bool) or not isinstance(raw_pk, (int, str)):
        return None
    try:
        return int(raw_pk)
    except ValueError:
        return None


class SurfaceStorageItemListSerializer(serializers.ListSerializer):
    """Drops storage items whose file is not a live file of the caller's organization.

    Deleting a storage file bins it and unlinks it from every surface, but an editor
    holding the surface from before the delete still sends the file back. Binned,
    purged, unknown and other-organization ids are all dropped the same way, so the
    response never tells a caller whether a file exists in another organization.
    Items whose `storage_file` is not a plain id are kept for normal validation to
    reject. Errors on retained items are indexed against the list after the dropped
    items are removed. Float ids and QueryDict input are not filtered.

    A stored row whose file the caller cannot view is theirs to keep, not to change: the
    read shows its `storage_file` as null (`_HiddenStorageFileReadsAsNullMixin`). It is
    kept as stored whatever the list says: a null `storage_file` stands for such a row,
    and an item naming its file changes nothing. A file the row does not hold yet that
    the caller cannot view is dropped like a missing one.

    Left out where it has a default (an empty list), the list is read as sent empty, so
    the rows the caller cannot view are kept there too; without a default, leaving it
    out leaves the stored rows alone.
    """

    def validate_empty_values(self, data):
        if data is empty and self.default is not empty:
            return False, []
        return super().validate_empty_values(data)

    def to_internal_value(self, data):
        if self.context.get("request") is None or not isinstance(data, list):
            return super().to_internal_value(data)

        kept = self._rows_of_hidden_files()
        if kept:
            kept_file_ids = {row["storage_file"].pk for row in kept}
            data = [
                item
                for item in data
                if not isinstance(item, Mapping)
                or (
                    item.get("storage_file") is not None
                    and _storage_file_pk(item) not in kept_file_ids
                )
            ]

        item_pks = [_storage_file_pk(item) for item in data]
        referenced_pks = {pk for pk in item_pks if pk is not None}
        if referenced_pks:
            live_pks = set(
                self.child.fields["storage_file"]
                .get_queryset()
                .filter(pk__in=referenced_pks)
                .values_list("pk", flat=True)
            )
            data = [
                item
                for item, pk in zip(data, item_pks, strict=True)
                if pk is None or pk in live_pks
            ]
        return [*super().to_internal_value(data), *kept]

    def _rows_of_hidden_files(self) -> list[dict]:
        """The stored rows of this list whose file the caller cannot view, as validated rows."""
        saved_row, path = _saved_row_and_path_to(self)
        if saved_row is None:
            return []
        stored_items = _values_at(saved_row, path)
        if not stored_items:
            return []
        references = _RequestReferences.of(self.context["request"])
        file_ids = {item.storage_file_id for item in stored_items}
        references.load(_FILE_KIND_CODE, file_ids)
        return _validated_rows_of(
            item
            for item in stored_items
            if not _is_viewable(references.get(_FILE_KIND_CODE, item.storage_file_id))
        )


class SurfaceStorageItemWriteSerializer(serializers.Serializer):
    class Meta:
        list_serializer_class = SurfaceStorageItemListSerializer

    # View on the file; what an agent may then do with it is the surface's own setting.
    storage_file = EntityPermissionRelatedField(kind="file")
    can_list = serializers.ChoiceField(choices=StorageAccess.choices, default=StorageAccess.UNSET)

    def validate_storage_file(self, storage_file):
        # A path a credential would normalize to another one (indexed before keys were
        # checked) is never granted: refused like a file that does not exist.
        if not is_normalized_path(storage_file.path):
            raise serializers.ValidationError(
                self.fields["storage_file"]
                .error_messages["does_not_exist"]
                .format(pk_value=storage_file.pk),
                code="does_not_exist",
            )
        return storage_file

    can_view = serializers.ChoiceField(choices=StorageAccess.choices, default=StorageAccess.UNSET)
    can_edit = serializers.ChoiceField(choices=StorageAccess.choices, default=StorageAccess.UNSET)
    can_delete = serializers.ChoiceField(choices=StorageAccess.choices, default=StorageAccess.UNSET)


class SurfaceNaiveSearchConfigWriteSerializer(serializers.Serializer):
    search_limit = serializers.IntegerField(
        default=3, min_value=SEARCH_LIMIT_MIN, max_value=SEARCH_LIMIT_MAX
    )
    similarity_threshold = serializers.DecimalField(
        default="0.20",
        max_digits=3,
        decimal_places=2,
        min_value=SIMILARITY_THRESHOLD_MIN,
        max_value=SIMILARITY_THRESHOLD_MAX,
    )
    is_suggested = serializers.BooleanField(default=False)


def _prompt_field():
    return serializers.CharField(
        required=False, allow_null=True, default=None, max_length=SEARCH_PROMPT_MAX_LENGTH
    )


def _token_field(default):
    return serializers.IntegerField(
        default=default, min_value=MIN_TOKEN_FIELD_VALUE, max_value=MAX_TOKEN_FIELD_VALUE
    )


def _optional_token_field():
    return serializers.IntegerField(
        required=False,
        allow_null=True,
        default=None,
        min_value=MIN_OPTIONAL_TOKEN_FIELD_VALUE,
        max_value=MAX_TOKEN_FIELD_VALUE,
    )


def _top_k_field(default):
    return serializers.IntegerField(default=default, min_value=TOP_K_MIN, max_value=TOP_K_MAX)


def _proportion_field(default):
    return serializers.FloatField(
        default=default,
        min_value=PROPORTION_MIN,
        max_value=PROPORTION_MAX,
        validators=[validate_finite_number],
    )


def _validate_proportion_sum_with_defaults(serializer, attrs, first_field, second_field):
    # A PATCH (partial root) skips field defaults, yet an omitted proportion is stored
    # with its default, so the sum must be checked against that default.
    values = {
        field_name: attrs.get(field_name, serializer.fields[field_name].default)
        for field_name in (first_field, second_field)
    }
    validate_proportion_sum(values, first_field, second_field)


def _temperature_field():
    return serializers.FloatField(
        default=0.0,
        min_value=TEMPERATURE_MIN,
        max_value=TEMPERATURE_MAX,
        validators=[validate_finite_number],
    )


class SurfaceGraphBasicSearchConfigWriteSerializer(serializers.Serializer):
    prompt = _prompt_field()
    k = _top_k_field(10)
    max_context_tokens = _token_field(12000)
    is_suggested = serializers.BooleanField(default=False)


class SurfaceGraphLocalSearchConfigWriteSerializer(serializers.Serializer):
    prompt = _prompt_field()
    text_unit_prop = _proportion_field(0.5)
    community_prop = _proportion_field(0.15)
    conversation_history_max_turns = serializers.IntegerField(
        default=5,
        min_value=CONVERSATION_HISTORY_MAX_TURNS_MIN,
        max_value=CONVERSATION_HISTORY_MAX_TURNS_MAX,
    )
    top_k_entities = _top_k_field(10)
    top_k_relationships = _top_k_field(10)
    max_context_tokens = _token_field(12000)
    is_suggested = serializers.BooleanField(default=False)

    def validate(self, attrs):
        _validate_proportion_sum_with_defaults(self, attrs, "text_unit_prop", "community_prop")
        return attrs


class SurfaceGraphGlobalSearchConfigWriteSerializer(serializers.Serializer):
    map_prompt = _prompt_field()
    reduce_prompt = _prompt_field()
    knowledge_prompt = _prompt_field()
    max_context_tokens = _token_field(12000)
    data_max_tokens = _token_field(12000)
    map_max_length = serializers.IntegerField(
        default=1000, min_value=RESPONSE_MAX_LENGTH_MIN, max_value=RESPONSE_MAX_LENGTH_MAX
    )
    reduce_max_length = serializers.IntegerField(
        default=2000, min_value=RESPONSE_MAX_LENGTH_MIN, max_value=RESPONSE_MAX_LENGTH_MAX
    )
    dynamic_community_selection = serializers.BooleanField(default=False)
    dynamic_search_threshold = serializers.IntegerField(
        default=1,
        min_value=DYNAMIC_SEARCH_THRESHOLD_MIN,
        max_value=DYNAMIC_SEARCH_THRESHOLD_MAX,
    )
    dynamic_search_keep_parent = serializers.BooleanField(default=False)
    dynamic_search_num_repeats = serializers.IntegerField(
        default=1,
        min_value=DYNAMIC_SEARCH_NUM_REPEATS_MIN,
        max_value=DYNAMIC_SEARCH_NUM_REPEATS_MAX,
    )
    dynamic_search_use_summary = serializers.BooleanField(default=False)
    dynamic_search_max_level = serializers.IntegerField(
        default=2, min_value=COMMUNITY_LEVEL_MIN, max_value=COMMUNITY_LEVEL_MAX
    )
    is_suggested = serializers.BooleanField(default=False)


class SurfaceGraphDriftSearchConfigWriteSerializer(serializers.Serializer):
    prompt = _prompt_field()
    reduce_prompt = _prompt_field()
    data_max_tokens = _token_field(12000)
    reduce_max_tokens = _optional_token_field()
    reduce_temperature = _temperature_field()
    reduce_max_completion_tokens = _optional_token_field()
    concurrency = serializers.IntegerField(
        default=32, min_value=DRIFT_CONCURRENCY_MIN, max_value=DRIFT_CONCURRENCY_MAX
    )
    drift_k_followups = serializers.IntegerField(
        default=20, min_value=DRIFT_K_FOLLOWUPS_MIN, max_value=DRIFT_K_FOLLOWUPS_MAX
    )
    primer_folds = serializers.IntegerField(
        default=5, min_value=PRIMER_FOLDS_MIN, max_value=PRIMER_FOLDS_MAX
    )
    primer_llm_max_tokens = _token_field(12000)
    n_depth = serializers.IntegerField(
        default=3, min_value=DRIFT_N_DEPTH_MIN, max_value=DRIFT_N_DEPTH_MAX
    )
    community_level = serializers.IntegerField(
        default=2, min_value=COMMUNITY_LEVEL_MIN, max_value=COMMUNITY_LEVEL_MAX
    )
    local_search_text_unit_prop = _proportion_field(0.9)
    local_search_community_prop = _proportion_field(0.1)
    local_search_top_k_mapped_entities = _top_k_field(10)
    local_search_top_k_relationships = _top_k_field(10)
    local_search_max_data_tokens = _token_field(12000)
    local_search_temperature = _temperature_field()
    local_search_top_p = serializers.FloatField(
        default=1.0, min_value=TOP_P_MIN, max_value=TOP_P_MAX, validators=[validate_finite_number]
    )
    local_search_n = serializers.IntegerField(
        default=1, min_value=LOCAL_SEARCH_N_MIN, max_value=LOCAL_SEARCH_N_MAX
    )
    local_search_llm_max_gen_tokens = _optional_token_field()
    local_search_llm_max_gen_completion_tokens = _optional_token_field()
    is_suggested = serializers.BooleanField(default=False)

    def validate(self, attrs):
        _validate_proportion_sum_with_defaults(
            self, attrs, "local_search_text_unit_prop", "local_search_community_prop"
        )
        return attrs


class SurfaceKnowledgeWriteSerializer(serializers.Serializer):
    collection = EntityPermissionRelatedField(kind="knowledge_source")
    naive_search_config = SurfaceNaiveSearchConfigWriteSerializer(
        required=False, allow_null=True, default=None
    )
    graph_basic_search_config = SurfaceGraphBasicSearchConfigWriteSerializer(
        required=False, allow_null=True, default=None
    )
    graph_local_search_config = SurfaceGraphLocalSearchConfigWriteSerializer(
        required=False, allow_null=True, default=None
    )
    graph_global_search_config = SurfaceGraphGlobalSearchConfigWriteSerializer(
        required=False, allow_null=True, default=None
    )
    graph_drift_search_config = SurfaceGraphDriftSearchConfigWriteSerializer(
        required=False, allow_null=True, default=None
    )


class SurfaceReadSerializer(
    ReferenceNamesSerializerMixin, LastEditFieldsSerializerMixin, serializers.ModelSerializer
):
    reference_name_fields = {"owner_agent": "agent"}

    python_tools = SurfacePythonToolReadSerializer(many=True, read_only=True)
    mcp_tools = SurfaceMcpToolReadSerializer(many=True, read_only=True)
    storage_items = SurfaceStorageItemReadSerializer(many=True, read_only=True)
    knowledge = SurfaceKnowledgeReadSerializer(many=True, read_only=True)

    class Meta:
        model = Surface
        fields = [
            "id",
            "org",
            "created_by",
            "name",
            "instructions",
            "owner_agent",
            "labels",
            "python_tools",
            "mcp_tools",
            "storage_items",
            "knowledge",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class SurfaceWriteSerializer(AuthorStampingSerializerMixin, serializers.Serializer):
    last_edit_state_serializer_class = SurfaceReadSerializer

    name = serializers.CharField(max_length=255)
    instructions = serializers.CharField(required=False, default="", allow_blank=True)
    python_tools = SurfacePythonToolWriteSerializer(many=True, required=False, default=list)
    mcp_tools = SurfaceMcpToolWriteSerializer(many=True, required=False, default=list)
    storage_items = SurfaceStorageItemWriteSerializer(many=True, required=False, default=list)
    knowledge = SurfaceKnowledgeWriteSerializer(many=True, required=False, default=list)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Owning a surface edits the agent: a new owner needs Edit on it.
        self.fields["owner_agent"] = EntityPermissionRelatedField(
            kind="agent",
            action=Permission.UPDATE,
            required=False,
            allow_null=True,
            default=None,
        )
        # No default: a write that omits `labels` must leave them untouched.
        self.fields["labels"] = OrgScopedPrimaryKeyRelatedField(
            many=True,
            queryset=Label.objects.filter(scope=Label.Scope.SURFACE),
            required=False,
        )

    def validate(self, attrs):
        SurfaceService.validate_surface_data(
            instance=self.instance,
            org_id=self.context["org_id"],
            attrs=attrs,
        )
        SurfaceValidator.validate_python_tools(attrs.get("python_tools", []))
        SurfaceValidator.validate_mcp_tools(attrs.get("mcp_tools", []))
        SurfaceValidator.validate_storage_items(attrs.get("storage_items", []))
        SurfaceValidator.validate_knowledge(attrs.get("knowledge", []))

        return attrs

    def create(self, validated_data):
        self._assert_file_access_may_be_set(None, validated_data)
        return SurfaceService.create_surface(
            org_id=validated_data.pop("org_id"),
            validated_data=validated_data,
        )

    def update(self, instance, validated_data):
        self._assert_file_access_may_be_set(instance, validated_data)
        partial = self.context.get("partial", False)
        return SurfaceService.update_surface(
            instance=instance,
            validated_data=validated_data,
            partial=partial,
        )

    def _assert_file_access_may_be_set(self, instance, validated_data) -> None:
        # Every agent the surface reaches gets its rows; runs before anything is written.
        _assert_surface_rows_may_be_set(
            _ceiling_for_request(self.context.get("request")), instance, validated_data
        )


class SurfacePatchWriteSerializer(SurfaceWriteSerializer):
    name = serializers.CharField(max_length=255, required=False)
    python_tools = SurfacePythonToolWriteSerializer(many=True, required=False)
    mcp_tools = SurfaceMcpToolWriteSerializer(many=True, required=False)
    storage_items = SurfaceStorageItemWriteSerializer(many=True, required=False)
    knowledge = SurfaceKnowledgeWriteSerializer(many=True, required=False)


class SurfaceCombineRequestSerializer(serializers.Serializer):
    # A surface of an agent the caller cannot view is refused like a missing id.
    surface_ids = _OwnerFollowingRelatedField(
        many=True,
        allow_empty=False,
        queryset=Surface.objects.all(),
        owner_kind="agent",
        owner_path="owner_agent",
    )

    def validate_surface_ids(self, value):
        if len(value) != len({s.pk for s in value}):
            raise serializers.ValidationError("Duplicate surface ids are not allowed.")

        return value


_COMBINED_FLAG_HELP = (
    "What all the surfaces give together on the file, hidden surfaces and rows included."
)


class CombinedSurfaceStorageItemSerializer(serializers.Serializer):
    """One file a row of the shown surfaces names, with what the surfaces give on it together."""

    storage_file = serializers.IntegerField(
        allow_null=True, help_text="Null for a file the caller cannot view."
    )
    can_list = serializers.ChoiceField(choices=StorageAccess.choices, help_text=_COMBINED_FLAG_HELP)
    can_view = serializers.ChoiceField(choices=StorageAccess.choices, help_text=_COMBINED_FLAG_HELP)
    can_edit = serializers.ChoiceField(choices=StorageAccess.choices, help_text=_COMBINED_FLAG_HELP)
    can_delete = serializers.ChoiceField(
        choices=StorageAccess.choices, help_text=_COMBINED_FLAG_HELP
    )
    affected_by_hidden = serializers.BooleanField(
        help_text=(
            "True when surfaces or rows the caller cannot see change a value on the file "
            "or, for a folder, on anything inside it. Nothing tells which or how many."
        )
    )


class CombinedSurfacePythonToolSerializer(serializers.Serializer):
    python_tool = serializers.IntegerField()
    mode = serializers.ChoiceField(choices=ToolMode.choices)
    name = serializers.CharField(allow_blank=True)
    description = serializers.CharField(allow_blank=True)
    settings = serializers.DictField()


class CombinedSurfaceKnowledgeSerializer(serializers.Serializer):
    collection = serializers.IntegerField()
    naive_search_config = SurfaceNaiveSearchConfigReadSerializer(allow_null=True)
    graph_basic_search_config = SurfaceGraphBasicSearchConfigReadSerializer(allow_null=True)
    graph_local_search_config = SurfaceGraphLocalSearchConfigReadSerializer(allow_null=True)
    graph_global_search_config = SurfaceGraphGlobalSearchConfigReadSerializer(allow_null=True)
    graph_drift_search_config = SurfaceGraphDriftSearchConfigReadSerializer(allow_null=True)


class CombinedSurfaceSerializer(serializers.Serializer):
    """The surfaces combined as the caller is shown them; the shape of a combine response."""

    instructions = serializers.CharField(allow_blank=True)
    python_tools = CombinedSurfacePythonToolSerializer(many=True)
    mcp_tools = SurfaceMcpToolWriteSerializer(many=True)
    knowledge = CombinedSurfaceKnowledgeSerializer(many=True)
    storage_items = CombinedSurfaceStorageItemSerializer(many=True)


class SurfaceUsageAgentSerializer(serializers.Serializer):
    id = serializers.IntegerField(
        allow_null=True, help_text="Null for an agent the caller cannot view."
    )
    name = serializers.CharField()
    place = serializers.ChoiceField(
        choices=SurfacePlace.choices,
        allow_null=True,
        help_text="Null for an agent the caller cannot view.",
    )


class SurfaceUsageNodeSerializer(serializers.Serializer):
    id = serializers.IntegerField(help_text="Primary key of the task or agent node.")
    node_name = serializers.CharField()
    node_type = serializers.ChoiceField(choices=["task", "agent"])
    agent_id = serializers.IntegerField(
        allow_null=True, help_text="Null without an agent, or for an agent the caller cannot view."
    )
    agent_name = serializers.CharField(allow_null=True)


class SurfaceUsageFlowSerializer(serializers.Serializer):
    id = serializers.IntegerField(
        allow_null=True, help_text="Null for a flow the caller cannot view; it has no nodes then."
    )
    name = serializers.CharField()
    nodes = SurfaceUsageNodeSerializer(many=True)


class SurfaceUsageSerializer(serializers.Serializer):
    agents = SurfaceUsageAgentSerializer(many=True)
    flows = SurfaceUsageFlowSerializer(many=True)
    hidden_agent_count = serializers.IntegerField(
        help_text="Always 0: agents the caller cannot view are listed by name."
    )
    hidden_flow_count = serializers.IntegerField(
        help_text="Always 0: flows the caller cannot view are listed by name."
    )
