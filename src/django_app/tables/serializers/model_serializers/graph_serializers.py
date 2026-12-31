from functools import cached_property

from agents.serializers.surface_serializers import _HiddenStorageFileReadsAsNullMixin
from django.db import transaction
from django.db.models import Prefetch
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver, _shown_reference
from rbac.authorship import (
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    authorship_prefetches,
)
from rbac.authorship.policy import AUTHOR_FIELD
from rbac.models.enums import Permission
from rbac.scoping.fields import (
    OrgScopedPrimaryKeyRelatedField,
    OrgScopedUniqueValidator,
)
from rbac.serializers.entity_permission_fields import EntityActionsAllowedSerializerMixin
from rest_framework import serializers
from tables.models.graph_models import (
    Graph,
    GraphNote,
    GraphOrganization,
    GraphOrganizationUser,
    GraphSessionMessage,
    GraphStorageFilePermission,
)
from tables.models.label_models import Label
from tables.serializers.base_serializer import BaseGraphEntityMixin
from tables.serializers.model_serializers.node_serializers.basic_node_serializers import (
    AgentNodeSerializer,
    AudioTranscriptionNodeSerializer,
    EdgeSerializer,
    FileExtractorNodeSerializer,
    KeyValueNodeSerializer,
    KnowledgeNodeReadSerializer,
    PythonNodeSerializer,
    SubGraphNodeSerializer,
    TaskNodeSerializer,
)
from tables.serializers.model_serializers.node_serializers.flow_control_serializers import (
    ClassificationDecisionTableNodeSerializer,
    DecisionTableNodeSerializer,
    EndNodeSerializer,
    HumanApprovalNodeSerializer,
    StartNodeSerializer,
)
from tables.serializers.model_serializers.node_serializers.trigger_serializers import (
    ScheduleTriggerNodeSerializer,
    TelegramTriggerNodeSerializer,
    WebhookTriggerNodeSerializer,
)
from tables.serializers.model_serializers.tag_serializers import GraphTagSerializer
from tables.serializers.utils.reference_names import ReferenceNamesSerializerMixin
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin
from tables.services.machine_file_access.file_access_entries import entry_path
from tables.services.machine_file_access.flow_files import flow_file_actions
from tables.validators.note_metadata import validate_note_metadata


class GraphNoteSerializer(
    ExcludeSoftDeleteFieldsMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    BaseGraphEntityMixin,
    serializers.ModelSerializer,
):
    graph = OrgScopedPrimaryKeyRelatedField(queryset=Graph.objects.all())

    class Meta(BaseGraphEntityMixin.Meta):
        model = GraphNote
        fields = "__all__"

    def validate_metadata(self, value):
        validate_note_metadata(value)
        return value


class GraphSessionMessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = GraphSessionMessage
        fields = "__all__"

    def to_representation(self, instance):
        data = super().to_representation(instance)
        message_data = data.get("message_data") or {}
        if message_data.get("message_type") != "subgraph_start":
            return data

        exec_id = message_data.get("subgraph_execution_id")
        if not exec_id:
            return data

        subtree_messages = list(
            GraphSessionMessage.objects.filter(
                session_id=instance.session_id,
                message_data__subgraph_execution_ids__contains=[exec_id],
            )
            .exclude(id=instance.id)
            .values("parent_subgraph_execution_id", "message_data", "name")
        )

        exec_to_subgraph_id = {exec_id: message_data.get("subgraph_id")}
        counts_by_exec_id: dict[str, dict[str, int]] = {}
        for msg in subtree_messages:
            msg_data = msg["message_data"] or {}
            msg_type = msg_data.get("message_type")
            if not msg_type:
                continue

            if msg_type == "subgraph_start":
                child_exec = msg_data.get("subgraph_execution_id")
                child_sgid = msg_data.get("subgraph_id")
                if child_exec and child_sgid is not None:
                    exec_to_subgraph_id[child_exec] = child_sgid

            parent_exec = msg["parent_subgraph_execution_id"]
            if not parent_exec:
                continue
            parent_exec = str(parent_exec)

            per_type = counts_by_exec_id.setdefault(parent_exec, {})
            per_type[msg_type] = per_type.get(msg_type, 0) + 1

        messages_count_by_subgraph: dict[int, dict[str, int]] = {}
        for e_id, per_type in counts_by_exec_id.items():
            sgid = exec_to_subgraph_id.get(e_id)
            if sgid is None:
                continue
            agg = messages_count_by_subgraph.setdefault(sgid, {})
            for msg_type, count in per_type.items():
                agg[msg_type] = agg.get(msg_type, 0) + count

        data["message_data"] = {
            **message_data,
            "messages_count_by_subgraph": messages_count_by_subgraph,
        }
        return data


class GraphOrganizationSerializer(serializers.ModelSerializer):
    # Read-only: org is derived from graph.org and the row is created
    # alongside its graph (see GraphViewSet.perform_create), so this
    # serializer only ever needs to expose the current state.
    class Meta:
        model = GraphOrganization
        fields = ["id", "graph", "persistent_variables", "user_variables"]
        read_only_fields = ["id", "graph", "persistent_variables", "user_variables"]


class GraphOrganizationUserSerializer(serializers.ModelSerializer):
    # TODO refactor to use user_variable for persistent variables
    class Meta:
        model = GraphOrganizationUser
        fields = ["id", "graph", "organization_user", "persistent_variables"]
        read_only_fields = ["id", "persistent_variables"]


class GraphLightBaseSerializer(serializers.ModelSerializer):
    tags = GraphTagSerializer(many=True, read_only=True)
    label_ids = serializers.PrimaryKeyRelatedField(many=True, read_only=True, source="labels")

    class Meta:
        model = Graph
        fields = [
            "id",
            "name",
            "description",
            "tags",
            "epicchat_enabled",
            "label_ids",
            "created_at",
            "updated_at",
            "save_version",
        ]


class GraphLightSerializer(
    EntityActionsAllowedSerializerMixin, LastEditFieldsSerializerMixin, GraphLightBaseSerializer
):
    subflows = serializers.SerializerMethodField()

    class Meta(GraphLightBaseSerializer.Meta):
        fields = [*GraphLightBaseSerializer.Meta.fields, "created_by", "subflows"]

    def get_subflows(self, obj):
        request = self.context.get("request")
        # Without a request this is an internal render, with no caller to hide from.
        if request is None:
            graphs = Graph.objects.get_transitive_subflows(obj.id)
            return GraphLightBaseSerializer(graphs, many=True).data
        return self._subflows_of_the_rendered_flows.shown_from(obj.id)

    @cached_property
    def _subflows_of_the_rendered_flows(self) -> "_SubflowsShownToTheCaller":
        """Read once for every flow this serializer renders: a list's child serves every row."""
        if isinstance(self.parent, serializers.ListSerializer):
            rendered = self.parent.instance
        else:
            rendered = [self.instance]
        return _SubflowsShownToTheCaller([flow.pk for flow in rendered], self.context["request"])


class _SubflowsShownToTheCaller:
    """The subflows reachable from some flows through flows the caller may view.

    A subflow the caller cannot view is shown by its name only, like any item a visible
    one references, and nothing is followed through it: what it uses is its own content.
    Three queries for all the flows together, however many: the links, the flows with the
    caller's actions on them, and their tags.
    """

    def __init__(self, root_ids: list[int], request):
        links = Graph.objects._transitive_subflow_links(root_ids)
        self._subflows_of: dict[int, list[int]] = {}
        for flow_id, subflow_id in links:
            self._subflows_of.setdefault(flow_id, []).append(subflow_id)
        self._flows = list(
            EntityPermissionResolver.for_request(request).with_actions(
                kind_for("flow"),
                Graph.objects.filter(
                    id__in={subflow_id for _, subflow_id in links}
                ).prefetch_related("tags"),
            )
        )
        self._viewable = {
            flow.pk: bool(getattr(flow, _MASK_ANNOTATION) & Permission.READ) for flow in self._flows
        }

    def shown_from(self, root_id: int) -> list[dict]:
        """The subflows reachable from the flow `root_id`, in the order the flows were read."""
        reached, frontier = set(), [root_id]
        while frontier:
            next_frontier = []
            for flow_id in frontier:
                for subflow_id in self._subflows_of.get(flow_id, ()):
                    if subflow_id in reached or subflow_id not in self._viewable:
                        continue
                    reached.add(subflow_id)
                    if self._viewable[subflow_id]:
                        next_frontier.append(subflow_id)
            frontier = next_frontier
        return [
            GraphLightBaseSerializer(flow).data
            if self._viewable[flow.pk]
            else _shown_reference(flow.pk, flow.name, viewable=False)
            for flow in self._flows
            if flow.pk in reached
        ]


class GraphStorageFilePermissionSerializer(
    _HiddenStorageFileReadsAsNullMixin, ReferenceNamesSerializerMixin, serializers.ModelSerializer
):
    """One row of a flow's Flow files: a storage file or folder and the actions the flow may take on it.

    `storage_file` is null when the caller cannot view the file, and `reference_names`
    holds its name; for a file they can view it holds its path, a folder's ending with
    "/", as the flow's storage access summary tells it. Written with the flow's bulk
    save, never here.
    """

    reference_name_fields = {"storage_file": "file"}

    actions = serializers.SerializerMethodField()

    class Meta:
        model = GraphStorageFilePermission
        fields = ["storage_file", "actions"]
        read_only_fields = fields
        # For the schema: the id reads as null for a file the caller cannot view.
        extra_kwargs = {"storage_file": {"allow_null": True}}

    def get_actions(self, row: GraphStorageFilePermission) -> list[str]:
        return flow_file_actions(row.permissions)

    def to_representation(self, row: GraphStorageFilePermission):
        data = super().to_representation(row)
        if data.get("storage_file") is not None and "reference_names" in data:
            data["reference_names"]["storage_file"] = entry_path(
                row.storage_file.path, row.storage_file.item_type
            )
        return data


class GraphLastEditStateSerializer(serializers.ModelSerializer):
    """The Graph's own persisted fields, compared to detect an edit of the Graph itself.

    Nodes and edges are left out: nodes record their own last edits, and a Graph REST
    write cannot change either.
    """

    label_ids = serializers.PrimaryKeyRelatedField(many=True, read_only=True, source="labels")

    class Meta:
        model = Graph
        fields = [
            "uuid",
            "name",
            "description",
            "metadata",
            "time_to_live",
            "enable_persistent_variables",
            "epicchat_enabled",
            "tags",
            "label_ids",
        ]


class GraphSerializer(
    EntityActionsAllowedSerializerMixin,
    AuthorStampingSerializerMixin,
    LastEditFieldsSerializerMixin,
    serializers.ModelSerializer,
):
    last_edit_state_serializer_class = GraphLastEditStateSerializer

    # Reverse relationships
    python_node_list = PythonNodeSerializer(many=True, read_only=True)
    file_extractor_node_list = FileExtractorNodeSerializer(many=True, read_only=True)
    key_value_node_list = KeyValueNodeSerializer(many=True, read_only=True)
    audio_transcription_node_list = AudioTranscriptionNodeSerializer(many=True, read_only=True)
    edge_list = EdgeSerializer(many=True, read_only=True)
    webhook_trigger_node_list = WebhookTriggerNodeSerializer(many=True, read_only=True)
    start_node_list = StartNodeSerializer(many=True, read_only=True)
    decision_table_node_list = DecisionTableNodeSerializer(many=True, read_only=True)
    classification_decision_table_node_list = ClassificationDecisionTableNodeSerializer(
        many=True, read_only=True
    )
    subgraph_node_list = SubGraphNodeSerializer(many=True, read_only=True)
    knowledge_node_list = KnowledgeNodeReadSerializer(many=True, read_only=True)
    task_node_list = TaskNodeSerializer(many=True, read_only=True)
    agent_node_list = AgentNodeSerializer(many=True, read_only=True)
    end_node_list = EndNodeSerializer(many=True, read_only=True, source="end_node")
    telegram_trigger_node_list = TelegramTriggerNodeSerializer(many=True, read_only=True)
    schedule_trigger_node_list = ScheduleTriggerNodeSerializer(many=True, read_only=True)
    human_approval_node_list = HumanApprovalNodeSerializer(many=True, read_only=True)
    label_ids = OrgScopedPrimaryKeyRelatedField(
        many=True,
        source="labels",
        queryset=Label.objects.filter(scope=Label.Scope.FLOW),
        required=False,
    )
    graph_note_list = GraphNoteSerializer(many=True, read_only=True)
    storage_file_permissions = GraphStorageFilePermissionSerializer(many=True, read_only=True)
    save_version = serializers.IntegerField(required=True)
    name = serializers.CharField(
        validators=[
            OrgScopedUniqueValidator(
                queryset=Graph.objects.all(),
                message="A flow with this name already exists.",
            )
        ]
    )

    class Meta:
        model = Graph
        fields = [
            "id",
            "uuid",
            "name",
            "metadata",
            "description",
            "python_node_list",
            "file_extractor_node_list",
            "key_value_node_list",
            "audio_transcription_node_list",
            "edge_list",
            "webhook_trigger_node_list",
            "decision_table_node_list",
            "classification_decision_table_node_list",
            "subgraph_node_list",
            "task_node_list",
            "agent_node_list",
            "knowledge_node_list",
            "start_node_list",
            "end_node_list",
            "time_to_live",
            "enable_persistent_variables",
            "epicchat_enabled",
            "telegram_trigger_node_list",
            "schedule_trigger_node_list",
            "human_approval_node_list",
            "label_ids",
            "graph_note_list",
            "storage_file_permissions",
            "save_version",
            "node_number_seq",
            "created_by",
            "created_at",
        ]
        # Derived on Domain save — never set directly by the client.
        # node_number_seq is the node-number counter, advanced only by NodeNumberService.
        read_only_fields = [
            "enable_persistent_variables",
            "node_number_seq",
            "created_by",
            "created_at",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance is None:
            self.fields["save_version"].required = False

    @classmethod
    def authorship_prefetch_lookups(cls) -> list[Prefetch]:
        """Prefetches that let this serializer render every author and last edit without a query per row.

        Derived from the declared node-list fields, so a new node list is covered as soon
        as its serializer carries LastEditFieldsSerializerMixin; its author is prefetched
        only when that serializer exposes `created_by`.
        """
        node_serializers = {
            field.source or field_name: field.child
            for field_name, field in cls._declared_fields.items()
            if isinstance(field, serializers.ListSerializer)
            and isinstance(field.child, LastEditFieldsSerializerMixin)
        }
        return [
            *authorship_prefetches(),
            *(
                prefetch
                for relation, node_serializer in node_serializers.items()
                for prefetch in authorship_prefetches(
                    relation, author=AUTHOR_FIELD in node_serializer.fields
                )
            ),
            # SubGraphNodeSerializer renders the referenced flow, author included, with
            # GraphLightSerializer.
            *authorship_prefetches("subgraph_node_list__subgraph"),
        ]

    def create(self, validated_data):
        labels = validated_data.pop("labels", [])
        validated_data.pop("save_version", None)
        instance = super().create(validated_data)
        instance.labels.set(labels)
        return instance

    def update(self, instance, validated_data):
        labels = validated_data.pop("labels", None)

        if "save_version" not in validated_data:
            raise serializers.ValidationError(
                {"save_version": "This field is required for updates."}
            )
        expected_save_version = validated_data.pop("save_version")

        with transaction.atomic():
            Graph.increment_version_if_current(pk=instance.pk, expected=expected_save_version)
            instance.refresh_from_db(fields=["save_version"])
            instance = super().update(instance, validated_data)

        if labels is not None:
            instance.labels.set(labels)

        # The counter may have moved since this instance was loaded; return the stored one.
        instance.refresh_from_db(fields=["save_version", "node_number_seq"])
        return instance
