from rest_framework import serializers

from tables.models import (
    Condition,
    ConditionGroup,
    DecisionTableNode,
    Edge,
    EndNode,
    Graph,
    StartNode,
    SubGraphNode,
    TelegramTriggerNode,
    TelegramTriggerNodeField,
)
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES
from tables.models.graph_models import ScheduleTriggerNode
from tables.serializers.utils.soft_delete_fields import ExcludeSoftDeleteFieldsMixin


class BaseNodeImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    node_type = serializers.CharField(required=False)
    graph = serializers.PrimaryKeyRelatedField(queryset=Graph.objects.all(), write_only=True)

    class Meta:
        model = None
        exclude = ["created_at", "updated_at", "created_by"]


class StartNodeImportSerializer(BaseNodeImportSerializer):
    class Meta(BaseNodeImportSerializer.Meta):
        model = StartNode
        exclude = ["created_at", "updated_at", "created_by"]


class ConditionImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    condition_group = serializers.PrimaryKeyRelatedField(read_only=True)

    class Meta:
        model = Condition
        fields = "__all__"


class ConditionGroupImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    conditions = ConditionImportSerializer(many=True, required=False, read_only=True)
    decision_table_node = serializers.PrimaryKeyRelatedField(read_only=True)
    decision_table_node_id = serializers.PrimaryKeyRelatedField(
        queryset=DecisionTableNode.objects.all(),
        source="decision_table_node",
        write_only=True,
    )

    class Meta:
        model = ConditionGroup
        fields = "__all__"


class DecisionTableNodeImportSerializer(BaseNodeImportSerializer):
    condition_groups = ConditionGroupImportSerializer(many=True, required=False, read_only=True)

    class Meta(BaseNodeImportSerializer.Meta):
        model = DecisionTableNode
        exclude = ["created_at", "updated_at", "created_by"]


class TelegramTriggerNodeFieldImportSerializer(
    ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer
):
    class Meta:
        model = TelegramTriggerNodeField
        exclude = ["telegram_trigger_node"]


class TelegramTriggerNodeImportSerializer(BaseNodeImportSerializer):
    fields = TelegramTriggerNodeFieldImportSerializer(many=True, read_only=True)

    class Meta:
        model = TelegramTriggerNode
        exclude = ["created_at", "updated_at", "created_by", "telegram_bot_api_key_secret"]


class EndNodeImportSerializer(BaseNodeImportSerializer):
    class Meta(BaseNodeImportSerializer.Meta):
        model = EndNode
        exclude = ["created_at", "updated_at", "created_by"]


class SubgraphNodeImportSerializer(BaseNodeImportSerializer):
    class Meta(BaseNodeImportSerializer.Meta):
        model = SubGraphNode
        exclude = ["created_at", "updated_at", "created_by"]


class EdgeImportSerializer(ExcludeSoftDeleteFieldsMixin, serializers.ModelSerializer):
    class Meta:
        model = Edge
        exclude = ["created_at", "updated_at", "graph"]


class GraphImportSerializer(serializers.ModelSerializer):
    edge_list = EdgeImportSerializer(many=True, read_only=True)
    nodes = serializers.JSONField(required=False)

    class Meta:
        model = Graph
        exclude = [
            "tags",
            "created_at",
            "updated_at",
            "labels",
            "save_version",
            "created_by",
            # The node-number counter belongs to the target graph, never to a file.
            "node_number_seq",
            # Deletion goes through DeleteService, never through a crafted import file.
            *SOFT_DELETE_FIELD_NAMES,
        ]


class ScheduleTriggerNodeImportSerializer(BaseNodeImportSerializer):
    class Meta(BaseNodeImportSerializer.Meta):
        model = ScheduleTriggerNode
        exclude = ["created_at", "updated_at", "created_by"]

    def create(self, validated_data):
        # Schedule config is preserved verbatim; activation state is reset so
        # an imported flow never starts firing on its own — user must enable
        # it explicitly after reviewing the imported schedule.
        validated_data["is_active"] = False
        validated_data["current_runs"] = 0
        validated_data["next_run_date_time"] = None
        validated_data["missed_run_at"] = None
        return super().create(validated_data)
