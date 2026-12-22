from rest_framework import serializers
from tables.serializers.model_serializers import (
    AgentNodeSerializer,
    AudioTranscriptionNodeSerializer,
    ClassificationDecisionTableNodeSerializer,
    DecisionTableNodeSerializer,
    EdgeSerializer,
    EndNodeSerializer,
    FileExtractorNodeSerializer,
    GraphNoteSerializer,
    KeyValueNodeSerializer,
    KnowledgeNodeReadSerializer,
    KnowledgeNodeSerializer,
    PythonNodeSerializer,
    ScheduleTriggerNodeSerializer,
    StartNodeSerializer,
    SubGraphNodeSerializer,
    TaskNodeSerializer,
    TelegramTriggerNodeSerializer,
    WebhookTriggerNodeSerializer,
)
from tables.serializers.model_serializers.node_serializers.flow_control_serializers import (
    ClassificationConditionGroupSectionSerializer,
)


class BulkSaveEntityMixin:
    """
    Adjusts any node serializer for bulk-save input:
    id: optional/nullable, absent or null for new entities.
    temp_id: wire-only UUID, FE assigns to new nodes so edges can reference them
    before real DB ids are known. Never persisted
    node_number_hint: wire-only, the "#N" badge the editor showed for a new node.
    Only orders the nodes created in one save; the number comes from the counter.
    Ignored on update. Never persisted
    """

    def get_fields(self):
        fields = super().get_fields()
        fields["id"] = serializers.IntegerField(required=False, allow_null=True)
        fields["temp_id"] = serializers.UUIDField(required=False, allow_null=True, default=None)
        fields["node_number_hint"] = serializers.IntegerField(
            required=False, min_value=1, write_only=True
        )
        return fields


class StrictUUIDField(serializers.UUIDField):
    """UUIDField that accepts strings only; DRF would also take an integer as a uuid."""

    def to_internal_value(self, data):
        if not isinstance(data, str):
            self.fail("invalid")
        return super().to_internal_value(data)


class BulkSaveNodeMixin(BulkSaveEntityMixin):
    """
    Makes the node uuid writable for bulk-save input.
    Create: optional; the model generates one when it is omitted.
    Update: fixed; the stored value may be echoed, a different one is rejected.
    Uniqueness inside the graph is checked by GraphBulkSaveService.
    """

    def get_fields(self):
        fields = super().get_fields()
        fields["uuid"] = StrictUUIDField(required=False)
        return fields

    def validate_uuid(self, value):
        if self.instance is not None and value != self.instance.uuid:
            raise serializers.ValidationError("A node uuid cannot be changed.")
        return value


class PythonNodeBulkSerializer(BulkSaveNodeMixin, PythonNodeSerializer):
    pass


class FileExtractorNodeBulkSerializer(BulkSaveNodeMixin, FileExtractorNodeSerializer):
    pass


class KeyValueNodeBulkSerializer(BulkSaveNodeMixin, KeyValueNodeSerializer):
    pass


class AudioTranscriptionNodeBulkSerializer(BulkSaveNodeMixin, AudioTranscriptionNodeSerializer):
    pass


class StartNodeBulkSerializer(BulkSaveNodeMixin, StartNodeSerializer):
    pass


class EndNodeBulkSerializer(BulkSaveNodeMixin, EndNodeSerializer):
    pass


class SubGraphNodeBulkSerializer(BulkSaveNodeMixin, SubGraphNodeSerializer):
    pass


class TaskNodeBulkSerializer(BulkSaveNodeMixin, TaskNodeSerializer):
    pass


class AgentNodeBulkSerializer(BulkSaveNodeMixin, AgentNodeSerializer):
    pass


class ClassificationDecisionTableNodeBulkSerializer(
    BulkSaveNodeMixin, ClassificationDecisionTableNodeSerializer
):
    pass


class ClassificationConditionGroupSectionBulkSerializer(
    ClassificationConditionGroupSectionSerializer
):
    """
    Validates one section of a classification decision table in a bulk save.

    The client always sends the section id: bulk save upserts sections by it. Declaring
    `id` here also drops the UniqueValidator the model serializer adds for it, which
    would reject re-saving every stored section. An id that belongs to another node is
    refused at write time by SectionIdConflictError.
    """

    id = StrictUUIDField()


class DecisionTableNodeBulkSerializer(BulkSaveNodeMixin, DecisionTableNodeSerializer):
    pass


class GraphNoteBulkSerializer(BulkSaveNodeMixin, GraphNoteSerializer):
    pass


class KnowledgeNodeBulkSerializer(BulkSaveNodeMixin, KnowledgeNodeSerializer):
    # Search configs are saved beside the node; the read serializer includes them.
    last_edit_state_serializer_class = KnowledgeNodeReadSerializer


class WebhookTriggerNodeBulkSerializer(BulkSaveNodeMixin, WebhookTriggerNodeSerializer):
    pass


class TelegramTriggerNodeBulkSerializer(BulkSaveNodeMixin, TelegramTriggerNodeSerializer):
    pass


class ScheduleTriggerNodeBulkSerializer(BulkSaveNodeMixin, ScheduleTriggerNodeSerializer):
    pass


class EdgeBulkSerializer(BulkSaveEntityMixin, EdgeSerializer):
    """
    Bulk-save serializer for Edge.

    Edge endpoints now reference nodes by global node ID, not node_name.
    For nodes that are being created in the same bulk-save request (no DB id yet),
    FE supplies a temp UUID assigned to that node.  Exactly one of
    (start_node_id, start_temp_id) and one of (end_node_id, end_temp_id) must be set.
    """

    # Make model id fields optional — temp_id may be used instead.
    start_node_id = serializers.IntegerField(required=False, allow_null=True)
    end_node_id = serializers.IntegerField(required=False, allow_null=True)

    # Wire-only; resolved to real IDs in the service before DB write.
    start_temp_id = serializers.UUIDField(required=False, allow_null=True, default=None)
    end_temp_id = serializers.UUIDField(required=False, allow_null=True, default=None)

    def get_validators(self):
        # UniqueTogetherValidator (generated from Edge's UniqueConstraint) calls
        # enforce_required_fields(), which forces required=True on start_node_id /
        # end_node_id even though they're declared optional here (temp_id may be used
        # instead). A repeated (start, end) pair is reported by GraphBulkSaveService,
        # which can compare the final ends including temp ids; the DB constraint
        # remains the last line of defence.
        from rest_framework.validators import UniqueTogetherValidator

        return [v for v in super().get_validators() if not isinstance(v, UniqueTogetherValidator)]

    def validate(self, attrs):
        start_id = attrs.get("start_node_id")
        start_temp = attrs.get("start_temp_id")
        end_id = attrs.get("end_node_id")
        end_temp = attrs.get("end_temp_id")

        if bool(start_id) == bool(start_temp):
            raise serializers.ValidationError(
                "Provide exactly one of start_node_id or start_temp_id."
            )
        if bool(end_id) == bool(end_temp):
            raise serializers.ValidationError("Provide exactly one of end_node_id or end_temp_id.")
        return attrs


class DeletedEntitiesSerializer(serializers.Serializer):
    # Edge id fields declared explicitly because edges are not in NODE_TYPE_REGISTRY.
    edge_ids = serializers.ListField(child=serializers.IntegerField(), required=False, default=list)

    def get_fields(self):
        # Node id fields are injected from NODE_TYPE_REGISTRY so adding a new
        # node type to the registry automatically adds its delete field here.
        # Lazy import avoids a circular dependency at module load time.
        from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY

        fields = super().get_fields()
        for config in NODE_TYPE_REGISTRY:
            fields[config.delete_key] = serializers.ListField(
                child=serializers.IntegerField(), required=False, default=list
            )
        return fields


class GraphBulkSaveInputSerializer(serializers.Serializer):
    """
    Validates the top-level request shape at the API boundary
    Edge lists declared explicitly because edges are not in NODE_TYPE_REGISTRY
    """

    save_version = serializers.IntegerField(required=True)
    edge_list = serializers.ListField(child=serializers.DictField(), required=False, default=list)
    deleted = DeletedEntitiesSerializer(required=False, default=dict)
    # The flow's whole list of Flow files, `[{storage_file, actions}]`. No default: left
    # out, the save leaves the stored rows alone, where an empty list removes them. Its
    # entries are validated with the rest of the save (`FlowFileSave.validate`).
    storage_file_permissions = serializers.ListField(child=serializers.DictField(), required=False)

    def get_fields(self):
        """
        Node list fields are injected from NODE_TYPE_REGISTRY so adding a new
        node type automatically adds its list field here.
        """
        from tables.services.graph_bulk_save_service.registry import NODE_TYPE_REGISTRY

        fields = super().get_fields()
        for config in NODE_TYPE_REGISTRY:
            fields[config.list_key] = serializers.ListField(
                child=serializers.DictField(), required=False, default=list
            )
        return fields


class FlowFilesPreviewInputSerializer(serializers.Serializer):
    """The unsaved Flow files list a preview reads, in the shape the bulk save takes it.

    Its entries are validated as the save validates them (`FlowFileSave.validate`).
    """

    storage_file_permissions = serializers.ListField(child=serializers.DictField())
