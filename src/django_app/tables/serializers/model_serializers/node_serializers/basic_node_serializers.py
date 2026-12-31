from collections import Counter
from collections.abc import Mapping

import jsonschema
from agents.exceptions import SurfaceValidationError
from agents.models.surface_models import Surface
from agents.serializers.inline_surface_serializers import (
    AgentInlineSurfaceReadSerializer,
    AgentInlineSurfaceWriteSerializer,
    InlineSurfaceReadSerializer,
    InlineSurfaceWriteSerializer,
)
from agents.services.agent_inline_surface_service import AgentInlineSurfaceService
from agents.services.inline_surface_service import InlineSurfaceService
from agents.services.node_surface_service import NodeSurfaceService
from agents.validators.surface_validator import SurfaceValidator
from django.db import transaction
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from rbac.access.resolver import resolve_request_permissions
from rbac.authorship import AuthorStampingSerializerMixin, LastEditFieldsSerializerMixin
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_fields import (
    EntityPermissionRelatedField,
    _OwnerFollowingRelatedField,
)
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    AudioTranscriptionNode,
    Edge,
    FileExtractorNode,
    Graph,
    KeyValueNode,
    KnowledgeNode,
    PythonNode,
    SubGraphNode,
    TaskNode,
)
from tables.models.key_value_models import KeyValueTable
from tables.serializers.base_serializer import (
    BaseGraphEntityMixin,
    ContentHashWritableMixin,
)
from tables.serializers.knowledge_node_search_config_serializers import NestedSearchConfigSerializer
from tables.serializers.model_serializers.node_serializers.flow_file_pick_serializers import (
    FlowFilePicksSerializerMixin,
)
from tables.serializers.model_serializers.node_serializers.node_file_access_lock_serializers import (
    NodeFileAccessLockSerializerMixin,
)
from tables.serializers.model_serializers.python_serializers import PythonCodeSerializer
from tables.serializers.utils.mixins import (
    NestedPythonCodeMixin,
    assert_node_ref_in_graph,
)
from tables.serializers.utils.reference_names import ReferenceNamesSerializerMixin
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin
from tables.services.checked_save_locks import (
    FLOW_LOCKED_CONTEXT_KEY,
    lock_flow,
)
from tables.services.key_value_table_service import KeyValueTableService
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.stored_rows import _StoredNodeRows
from tables.services.machine_file_access.surface_rows import _assert_node_surfaces_may_be_set
from tables.services.rag_assignment_service import SearchConfigService
from tables.validators.human_approval_node_validator import (
    InlineSubflowHumanNodeGuard,
    inline_subflow_refusal,
)
from tables.validators.key_value_entries_validator import KeyValueEntriesValidator
from utils.logger import logger

# Top-level keywords a real JSON Schema might use even without "type" (e.g.
# "$ref", "allOf"). Used only to tell a bare field map ("reasoning":
# {"type": "string"}) apart from a legitimate-but-incomplete schema for the
# purpose of a tailored error message.
_JSON_SCHEMA_KEYWORDS = {
    "type",
    "$ref",
    "$schema",
    "allOf",
    "anyOf",
    "oneOf",
    "not",
    "enum",
    "const",
    "properties",
    "items",
    "additionalProperties",
    "required",
    "patternProperties",
    "definitions",
    "$defs",
}


def validate_output_schema(value):
    """Shared `output_schema` validator for TaskNode and AgentNode task serializers.

    Accepts `{}`/None (no enforcement) or a dict with a top-level "type" key
    that passes jsonschema meta-validation. Rejects everything else with a
    precise message, including a tailored hint when the value looks like a
    bare field map instead of a full JSON Schema.
    """
    if value is None or value == {}:
        return value

    if not isinstance(value, dict):
        raise serializers.ValidationError(
            f"output_schema must be {{}} or a full JSON Schema object, got {type(value).__name__}."
        )

    if "type" not in value:
        is_bare_field_map = all(
            isinstance(field_value, dict) for field_value in value.values()
        ) and not (_JSON_SCHEMA_KEYWORDS & value.keys())

        if is_bare_field_map:
            raise serializers.ValidationError(
                'output_schema must be {} or a full JSON Schema with a top-level "type", '
                'e.g. {"type": "object", "properties": {...}, "required": [...]}. '
                'Got a bare field map — wrap your fields under "properties".'
            )

        raise serializers.ValidationError(
            'output_schema must be {} or a full JSON Schema with a top-level "type" key, '
            'e.g. {"type": "object", "properties": {...}, "required": [...]}.'
        )

    try:
        jsonschema.validators.validator_for(value).check_schema(value)
    except jsonschema.exceptions.SchemaError as error:
        raise serializers.ValidationError(
            f"output_schema is not a valid JSON Schema: {error.message}"
        ) from error

    return value


class PythonNodeSerializer(
    FlowFilePicksSerializerMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    NestedPythonCodeMixin,
    serializers.ModelSerializer,
):
    python_code = PythonCodeSerializer()
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = PythonNode
        fields = "__all__"


class FileExtractorNodeSerializer(
    FlowFilePicksSerializerMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = FileExtractorNode
        fields = "__all__"


class KeyValueTableReferenceField(OrgScopedPrimaryKeyRelatedField):
    """A node's single-FK table reference that saves as no table when the id does not resolve.

    A flow editor left open while its table was deleted still sends that table's id; the
    database has already cleared it (SET_NULL), so the save stores no table instead of
    failing the whole flow. A table of another org is not in the queryset either, so it
    takes the same path: never bound, and indistinguishable from a deleted one. A value
    that is not a table id at all (`"abc"`) is still a validation error. Single FK only:
    not for `many=True`.

    Without a request in the context the scoped queryset is empty and nothing resolves;
    that programming error keeps the original `does_not_exist` error instead of silently
    saving no table.
    """

    def to_internal_value(self, data):
        try:
            return super().to_internal_value(data)
        except serializers.ValidationError as error:
            if error.get_codes() != ["does_not_exist"] or self.context.get("request") is None:
                raise
        logger.info(
            "Key-Value table {} is not in the active organization; saving the node with no table",
            data,
        )
        return None


class KeyValueNodeSerializer(
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    key_value_table = KeyValueTableReferenceField(
        queryset=KeyValueTable.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = KeyValueNode
        fields = "__all__"

    def validate(self, attrs):
        attrs = super().validate(attrs)
        mode = attrs.get("mode", getattr(self.instance, "mode", KeyValueNode.Mode.READ))
        entries = attrs.get("entries", getattr(self.instance, "entries", []))
        attrs["entries"] = KeyValueEntriesValidator().validate(mode, entries)
        table = attrs.get("key_value_table", getattr(self.instance, "key_value_table", None))
        # Only a change to what the node does with its table needs the mode's permissions, so
        # a user who may only view the table can still move or rename someone else's node.
        if table is not None and self._changes_table_use(table, mode, attrs["entries"]):
            KeyValueTableService().assert_can_configure(self.context["request"].user, table, mode)
        return attrs

    def _changes_table_use(self, table: KeyValueTable, mode: str, entries: list[dict]) -> bool:
        return (
            self.instance is None
            or table.pk != self.instance.key_value_table_id
            or mode != self.instance.mode
            or entries != self.instance.entries
        )


class KnowledgeNodeSerializer(
    ReferenceNamesSerializerMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    """Plain node serializer (no search configs). Base for bulk-save, which
    persists the config blocks separately via its saveable.

    rag_type ("naive"/"graph") and rag_id are stored verbatim as the FE sends them
    from /available-rags — no resolution here. RAG validation lives in
    KnowledgeNodeValidator, invoked by the viewset and the bulk-save saveable."""

    reference_name_fields = {"source_collection": "knowledge_source"}

    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())
    source_collection = EntityPermissionRelatedField(
        kind="knowledge_source", required=False, allow_null=True
    )

    class Meta:
        model = KnowledgeNode
        fields = "__all__"
        extra_kwargs = {
            "search_method": {"write_only": True},
        }


class KnowledgeNodeReadSerializer(KnowledgeNodeSerializer):
    """Adds the nested read-back of node-bound search configs, used for
    list/retrieve and inside GraphSerializer.knowledge_node_list."""

    search_configs = serializers.SerializerMethodField()

    def get_search_configs(self, node: KnowledgeNode) -> dict | None:
        return SearchConfigService.get_node_search_configs(node)


class KnowledgeNodeWriteSerializer(KnowledgeNodeSerializer):
    """Accepts a partial nested `search_configs` block and merges it into the
    node-bound config rows, touching only the fields provided."""

    search_configs = NestedSearchConfigSerializer(required=False, allow_null=True)

    def validate(self, attrs):
        graph = (attrs.get("search_configs") or {}).get("graph") or {}
        if graph.get("search_method") and not attrs.get("search_method"):
            attrs["search_method"] = graph["search_method"]
        return super().validate(attrs)

    @transaction.atomic
    def create(self, validated_data):
        search_configs_data = validated_data.pop("search_configs", None)
        node = super().create(validated_data)
        if search_configs_data:
            SearchConfigService.apply_node_search_configs(node, search_configs_data)
        return node

    @transaction.atomic
    def update(self, instance, validated_data):
        search_configs_data = validated_data.pop("search_configs", None)
        node = super().update(instance, validated_data)
        if search_configs_data:
            SearchConfigService.apply_node_search_configs(node, search_configs_data)
            node.refresh_from_db()
        return node

    def to_representation(self, instance):
        """Return the persisted nested config (read format), not the raw input."""
        data = super().to_representation(instance)
        data["search_configs"] = SearchConfigService.get_node_search_configs(instance)
        return data


class AudioTranscriptionNodeSerializer(
    FlowFilePicksSerializerMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = AudioTranscriptionNode
        fields = "__all__"


class EdgeSerializer(
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = Edge
        fields = "__all__"

    def validate(self, attrs):
        graph = attrs.get("graph") or getattr(self.instance, "graph", None)
        for field in ("start_node_id", "end_node_id"):
            node_id = attrs.get(field, getattr(self.instance, field, None))
            assert_node_ref_in_graph(node_id, graph, field)
        return attrs


# The references of a node's inline surface, read with the node's own so the inline
# surface, rendered on its own, adds no query.
_INLINE_SURFACE_REFERENCE_PATHS = {
    ("inline_surface", "python_tools", "python_tool"): "python_tool",
    ("inline_surface", "mcp_tools", "mcp_tool"): "mcp_tool",
    ("inline_surface", "storage_items", "storage_file"): "file",
    ("inline_surface", "knowledge", "collection"): "knowledge_source",
}


def _reads_surfaces(request) -> bool:
    """Whether the caller of `request` may see the surfaces of a node: surfaces READ; no request, no."""
    if request is None:
        return False
    return resolve_request_permissions(request).can(ResourceType.SURFACES, Permission.READ)


class SurfaceReadGateMixin:
    """Hides a node's `surface_list` / `inline_surface` from callers without surfaces
    READ, and ignores both fields in their writes.

    The editor posts back what it was shown, so the hidden (empty) values must not
    clear the node's surfaces, nor may such a caller attach surfaces it cannot read.
    The fields are dropped before validation, so their errors cannot reveal which
    surface ids exist.
    """

    def _can_read_surfaces(self) -> bool:
        return _reads_surfaces(self.context.get("request"))

    def to_internal_value(self, data):
        # A non-mapping body is left for super() to reject with its usual error.
        if isinstance(data, Mapping) and not self._can_read_surfaces():
            data = data.copy()
            data.pop("surface_list", None)
            data.pop("inline_surface", None)
        return super().to_internal_value(data)

    def _validate_node_surfaces(self, validate_surfaces, surfaces, agent_definition):
        """Run `validate_surfaces`, hiding which surfaces failed from a caller who cannot read them."""
        try:
            validate_surfaces(surfaces=surfaces, agent_definition=agent_definition)
        except SurfaceValidationError:
            if self._can_read_surfaces():
                raise
            raise SurfaceValidationError(
                detail={
                    "agent_definition": "This node has surfaces that the selected agent "
                    "cannot use. Ask someone who can view surfaces to update them first."
                }
            ) from None

    def _assert_surface_file_access_may_be_set(self, instance, validated_data) -> None:
        """Refuse a save that gives the node's agent file access in its flow the saver does not hold.

        Call it inside the save's transaction, before anything of the node is written; a
        stored node's update runs under `lock_flow_for_node_save` already
        (`NodeFileAccessLockSerializerMixin`). A node the save creates has
        its flow locked here when the save carries surfaces, so the flow's Flow files are
        judged as the last save of the flow left them (`_assert_node_surfaces_may_be_set`).
        """
        carries_surfaces = "surface_list" in validated_data or "inline_surface" in validated_data
        if instance is None and carries_surfaces and not self.context.get(FLOW_LOCKED_CONTEXT_KEY):
            flow = validated_data["graph"]
            lock_flow(flow.pk, flow.org_id)
        _assert_node_surfaces_may_be_set(
            _ceiling_for_request(self.context.get("request")),
            self.Meta.model,
            instance,
            validated_data,
            _StoredNodeRows.for_save(self.context, self.Meta.model, instance, validated_data),
        )

    def _redact_surfaces(self, data):
        """Blank the surface fields of a rendered node; call last in `to_representation`."""
        if not self._can_read_surfaces():
            data["surface_list"] = []
            data["inline_surface"] = None
        return data


class TaskNodeSerializer(
    NodeFileAccessLockSerializerMixin,
    ReferenceNamesSerializerMixin,
    SurfaceReadGateMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    inline_surface = InlineSurfaceWriteSerializer(required=False, allow_null=True, write_only=True)
    # Org isolation: agent_definition/surface_list/graph must belong to the
    # caller's active org — a cross-org pk is rejected exactly like a
    # non-existent one (no leak).
    reference_name_fields = {"agent_definition": "agent"}
    _preloaded_reference_paths = _INLINE_SURFACE_REFERENCE_PATHS

    agent_definition = EntityPermissionRelatedField(kind="agent", required=False, allow_null=True)
    # A surface follows its owner agent: one of an agent the caller cannot view is refused
    # like a missing one.
    surface_list = _OwnerFollowingRelatedField(
        queryset=Surface.objects.all(),
        owner_kind="agent",
        owner_path="owner_agent",
        many=True,
        required=False,
    )
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = TaskNode
        fields = "__all__"

    def validate_output_schema(self, value):
        return validate_output_schema(value)

    def validate(self, attrs):
        if "surface_list" in attrs:
            surfaces = attrs["surface_list"]
        elif "agent_definition" in attrs and self.instance is not None:
            surfaces = list(self.instance.surface_list.all())
        else:
            surfaces = None

        if not surfaces:
            return attrs

        if "agent_definition" in attrs:
            agent_definition = attrs["agent_definition"]
        else:
            agent_definition = self.instance.agent_definition if self.instance else None

        self._validate_node_surfaces(
            SurfaceValidator.validate_task_node_surfaces, surfaces, agent_definition
        )

        return attrs

    def create(self, validated_data):
        has_inline = "inline_surface" in validated_data
        surfaces_change = has_inline or "surface_list" in validated_data

        with transaction.atomic():
            self._assert_surface_file_access_may_be_set(None, validated_data)
            inline_data = validated_data.pop("inline_surface", None)
            node = super().create(validated_data)
            if has_inline:
                # Prime select_related cache so to_representation avoids a query.
                node.inline_surface = InlineSurfaceService.apply(task_node=node, data=inline_data)
            if surfaces_change:
                NodeSurfaceService.check_python_tool_names(
                    node, _resolver=EntityPermissionResolver.for_request(self.context["request"])
                )

        return node

    def update(self, instance, validated_data):
        has_inline = "inline_surface" in validated_data
        surfaces_change = has_inline or "surface_list" in validated_data

        with transaction.atomic():
            self._assert_surface_file_access_may_be_set(instance, validated_data)
            inline_data = validated_data.pop("inline_surface", None)
            node = super().update(instance, validated_data)
            if has_inline:
                # Refresh stale select_related cache; None evicts it so to_representation re-queries.
                node.inline_surface = InlineSurfaceService.apply(task_node=node, data=inline_data)
            if surfaces_change:
                NodeSurfaceService.check_python_tool_names(
                    node, _resolver=EntityPermissionResolver.for_request(self.context["request"])
                )

        return node

    def to_representation(self, instance):
        data = super().to_representation(instance)
        inline = getattr(instance, "inline_surface", None)
        data["inline_surface"] = (
            InlineSurfaceReadSerializer(inline, context=self.context).data if inline else None
        )
        return self._redact_surfaces(data)


class AgentNodeTaskWriteSerializer(serializers.Serializer):
    id = serializers.IntegerField(required=False, allow_null=True)
    temp_id = serializers.UUIDField(required=False, allow_null=True, write_only=True)
    name = serializers.CharField(max_length=255)
    order = serializers.IntegerField(min_value=0)
    instructions = serializers.CharField(required=False, default="", allow_blank=True)
    output_schema = serializers.JSONField(required=False, default=dict)
    context_task_temp_ids = serializers.ListField(
        child=serializers.UUIDField(), required=False, default=list, write_only=True
    )
    context_task_ids = serializers.ListField(
        child=serializers.IntegerField(), required=False, default=list, write_only=True
    )

    def validate_output_schema(self, value):
        return validate_output_schema(value)


class AgentNodeTaskReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = AgentNodeTask
        fields = [
            "id",
            "name",
            "order",
            "instructions",
            "output_schema",
            "context_tasks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = fields


class AgentNodeSerializer(
    NodeFileAccessLockSerializerMixin,
    ReferenceNamesSerializerMixin,
    SurfaceReadGateMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    tasks = AgentNodeTaskWriteSerializer(many=True, required=False)
    inline_surface = AgentInlineSurfaceWriteSerializer(
        required=False, allow_null=True, write_only=True
    )
    # Org isolation: agent_definition/surface_list/graph must belong to the
    # caller's active org — a cross-org pk is rejected exactly like a
    # non-existent one (no leak).
    reference_name_fields = {"agent_definition": "agent"}
    _preloaded_reference_paths = _INLINE_SURFACE_REFERENCE_PATHS

    agent_definition = EntityPermissionRelatedField(kind="agent", required=False, allow_null=True)
    # A surface follows its owner agent: one of an agent the caller cannot view is refused
    # like a missing one.
    surface_list = _OwnerFollowingRelatedField(
        queryset=Surface.objects.all(),
        owner_kind="agent",
        owner_path="owner_agent",
        many=True,
        required=False,
    )
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta:
        model = AgentNode
        fields = "__all__"

    def validate(self, attrs):
        if "tasks" in attrs:
            self._validate_task_ids_belong_to_node(attrs["tasks"])
            self._validate_tasks(attrs["tasks"])

        if "surface_list" in attrs:
            surfaces = attrs["surface_list"]
        elif "agent_definition" in attrs and self.instance is not None:
            surfaces = list(self.instance.surface_list.all())
        else:
            surfaces = None

        if not surfaces:
            return attrs

        if "agent_definition" in attrs:
            agent_definition = attrs["agent_definition"]
        else:
            agent_definition = self.instance.agent_definition if self.instance else None

        self._validate_node_surfaces(
            SurfaceValidator.validate_agent_node_surfaces, surfaces, agent_definition
        )

        return attrs

    def _validate_task_ids_belong_to_node(self, tasks_data):
        # A task id that is not one of this node's tasks (deleted, or owned by
        # another node) would otherwise be created as a new row while its
        # context links keep the stale id, breaking the FK or linking across nodes.
        supplied_ids = {task["id"] for task in tasks_data if task.get("id")}
        if not supplied_ids:
            return

        if self.instance is None:
            known_ids = set()
        else:
            known_ids = set(self.instance.tasks.values_list("id", flat=True))

        unknown_ids = sorted(supplied_ids - known_ids)
        if unknown_ids:
            raise serializers.ValidationError(
                {"tasks": f"Unknown task id(s) for this agent node: {unknown_ids}"}
            )

    @staticmethod
    def _validate_tasks(tasks_data):
        names = [task["name"] for task in tasks_data]
        duplicate_names = [name for name, count in Counter(names).items() if count > 1]

        if duplicate_names:
            raise serializers.ValidationError(
                {"tasks": f"Duplicate task names: {sorted(duplicate_names)}"}
            )

        order_by_temp_id = {
            task["temp_id"]: task["order"] for task in tasks_data if task.get("temp_id")
        }
        order_by_id = {task["id"]: task["order"] for task in tasks_data if task.get("id")}

        for task in tasks_data:
            order = task["order"]

            for ref_temp_id in task.get("context_task_temp_ids", []):
                if ref_temp_id not in order_by_temp_id or order_by_temp_id[ref_temp_id] >= order:
                    raise serializers.ValidationError(
                        {
                            "tasks": f"context_task_temp_ids must reference an earlier sibling task (temp_id={ref_temp_id})."
                        }
                    )

            for ref_id in task.get("context_task_ids", []):
                if ref_id not in order_by_id or order_by_id[ref_id] >= order:
                    raise serializers.ValidationError(
                        {
                            "tasks": f"context_task_ids must reference an earlier sibling task (id={ref_id})."
                        }
                    )

    def create(self, validated_data):
        tasks_data = validated_data.pop("tasks", [])
        has_inline = "inline_surface" in validated_data
        surfaces_change = has_inline or "surface_list" in validated_data

        with transaction.atomic():
            self._assert_surface_file_access_may_be_set(None, validated_data)
            inline_data = validated_data.pop("inline_surface", None)
            node = super().create(validated_data)
            self._save_tasks(node, tasks_data)
            if has_inline:
                # Prime select_related cache so to_representation avoids a query.
                node.inline_surface = AgentInlineSurfaceService.apply(
                    agent_node=node, data=inline_data
                )
            if surfaces_change:
                NodeSurfaceService.check_python_tool_names(
                    node, _resolver=EntityPermissionResolver.for_request(self.context["request"])
                )

        return node

    def update(self, instance, validated_data):
        has_tasks = "tasks" in validated_data
        tasks_data = validated_data.pop("tasks", None)
        has_inline = "inline_surface" in validated_data
        surfaces_change = has_inline or "surface_list" in validated_data

        with transaction.atomic():
            self._assert_surface_file_access_may_be_set(instance, validated_data)
            inline_data = validated_data.pop("inline_surface", None)
            node = super().update(instance, validated_data)
            if has_tasks:
                self._save_tasks(node, tasks_data)
            if has_inline:
                # Refresh stale select_related cache; None evicts it so to_representation re-queries.
                node.inline_surface = AgentInlineSurfaceService.apply(
                    agent_node=node, data=inline_data
                )
            if surfaces_change:
                NodeSurfaceService.check_python_tool_names(
                    node, _resolver=EntityPermissionResolver.for_request(self.context["request"])
                )

        return node

    @staticmethod
    def _save_tasks(node, tasks_data):
        """Upsert tasks by id, delete siblings missing from the payload, then
        resolve each task's context_tasks from temp_id/id references."""
        existing_tasks = {task.id: task for task in node.tasks.all()}
        incoming_ids = {task_data["id"] for task_data in tasks_data if task_data.get("id")}
        stale_ids = [task_id for task_id in existing_tasks if task_id not in incoming_ids]

        # Delete omitted siblings before upserting so freed `order` values are
        # available for updated/new tasks (unique constraint on agent_node+order).
        if stale_ids:
            AgentNodeTask.objects.filter(id__in=stale_ids).delete()
            for task_id in stale_ids:
                del existing_tasks[task_id]

        saved_tasks = []
        temp_id_to_task_id = {}

        for task_data in tasks_data:
            task_id = task_data.get("id")

            if task_id and task_id in existing_tasks:
                task = existing_tasks[task_id]
                task.name = task_data["name"]
                task.order = task_data["order"]
                task.instructions = task_data.get("instructions", "")
                task.output_schema = task_data.get("output_schema", {})
                task.save()
            else:
                task = AgentNodeTask.objects.create(
                    agent_node=node,
                    name=task_data["name"],
                    order=task_data["order"],
                    instructions=task_data.get("instructions", ""),
                    output_schema=task_data.get("output_schema", {}),
                )

            temp_id = task_data.get("temp_id")
            if temp_id:
                temp_id_to_task_id[temp_id] = task.id

            saved_tasks.append(
                (
                    task,
                    task_data.get("context_task_temp_ids", []),
                    task_data.get("context_task_ids", []),
                )
            )

        for task, context_temp_ids, context_task_ids in saved_tasks:
            resolved_ids = set(context_task_ids)
            resolved_ids.update(temp_id_to_task_id[temp_id] for temp_id in context_temp_ids)
            task.context_tasks.set(resolved_ids)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        data["tasks"] = AgentNodeTaskReadSerializer(instance.tasks.all(), many=True).data
        inline = getattr(instance, "inline_surface", None)
        data["inline_surface"] = (
            AgentInlineSurfaceReadSerializer(inline, context=self.context).data if inline else None
        )
        return self._redact_surfaces(data)


class AgentNodeTaskSerializer(serializers.ModelSerializer):
    agent_node = OrgScopedPrimaryKeyRelatedField(
        queryset=AgentNode.objects.all(),
        org_lookup="graph__org_id",
        help_text="Parent AgentNode this task belongs to.",
    )
    context_tasks = OrgScopedPrimaryKeyRelatedField(
        queryset=AgentNodeTask.objects.all(),
        many=True,
        required=False,
        org_lookup="agent_node__graph__org_id",
        help_text="Earlier sibling tasks whose outputs are injected as context for this task.",
    )

    class Meta:
        model = AgentNodeTask
        fields = [
            "id",
            "agent_node",
            "name",
            "order",
            "instructions",
            "output_schema",
            "context_tasks",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_output_schema(self, value):
        return validate_output_schema(value)

    def validate(self, attrs):
        agent_node = attrs.get("agent_node") or (self.instance and self.instance.agent_node)
        order = attrs.get("order")

        if order is None and self.instance:
            order = self.instance.order

        context_tasks = attrs.get("context_tasks", [])

        for ct in context_tasks:
            if ct.agent_node_id != agent_node.id:
                raise serializers.ValidationError(
                    {"context_tasks": "All referenced tasks must belong to the same agent_node."}
                )

            if order is not None and ct.order >= order:
                raise serializers.ValidationError(
                    {
                        "context_tasks": "Each context task must have a strictly lower `order` than this task."
                    }
                )

        return attrs


class SubGraphNodeSerializer(
    ReferenceNamesSerializerMixin,
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    ContentHashWritableMixin,
    serializers.ModelSerializer,
):
    reference_name_fields = {"subgraph": "flow"}

    # A new subflow needs View and Run on it: the node runs it.
    subgraph = EntityPermissionRelatedField(kind="flow", required=False, allow_null=True)
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = SubGraphNode
        fields = "__all__"

    def validate(self, attrs):
        graph = attrs.get("graph") or getattr(self.instance, "graph", None)
        subgraph = attrs.get("subgraph") or getattr(self.instance, "subgraph", None)

        if graph and subgraph and graph == subgraph:
            raise serializers.ValidationError("Graph and subgraph cannot be the same.")

        separate_session = attrs.get(
            "separate_session", getattr(self.instance, "separate_session", False)
        )
        if (
            subgraph is not None
            and not separate_session
            and InlineSubflowHumanNodeGuard.has_human_node(subgraph.id)
        ):
            raise serializers.ValidationError([inline_subflow_refusal()])

        return attrs

    def to_representation(self, instance):
        from tables.serializers.model_serializers.graph_serializers import (
            GraphLightSerializer,
        )

        data = super().to_representation(instance)
        if instance.subgraph_id is None:
            data["subgraph_detail"] = None
        elif self._shows_subflow_details(instance):
            data["subgraph_detail"] = GraphLightSerializer(
                instance.subgraph, context=self.context
            ).data
        else:
            # Only the name of a subflow the caller cannot view; the node's own `subgraph`
            # keeps its id.
            data["subgraph_detail"] = _shown_reference(
                instance.subgraph_id, instance.subgraph.name, viewable=False
            )
        return data

    def _shows_subflow_details(self, instance) -> bool:
        # A render no person reads (internal, change detection) has no caller to hide from.
        if not self._renders_for_a_person():
            return True
        subflow = self._referenced_item(instance, "subgraph")
        return subflow is not None and subflow.viewable
