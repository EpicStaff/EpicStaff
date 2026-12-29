from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from tables.services.example_flows.save_as_flow_service import USE_DEFAULT_CHOICE


class ExampleFlowSerializer(serializers.Serializer):
    slug = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    label_ids = serializers.ListField(child=serializers.IntegerField())
    order = serializers.IntegerField()
    has_trigger_nodes = serializers.BooleanField(source="requirements.has_trigger_nodes")


class ExampleFlowLabelSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    color = serializers.CharField()
    order = serializers.IntegerField()


class _AgentInstructionSerializer(serializers.Serializer):
    name = serializers.CharField()
    content = serializers.CharField()


class _AgentSummarySerializer(serializers.Serializer):
    key = serializers.CharField()
    name = serializers.CharField()
    description = serializers.CharField()
    instructions = _AgentInstructionSerializer(many=True)
    tool_names = serializers.ListField(child=serializers.CharField())
    node_uuids = serializers.ListField(
        child=serializers.CharField(),
        help_text="The uuids of the agent and task nodes that run this agent, in file order.",
    )


class _LlmSlotSerializer(serializers.Serializer):
    key = serializers.CharField()
    kind = serializers.ChoiceField(choices=["agent", "cdt"])
    label = serializers.CharField()


class _KnowledgeSlotSerializer(serializers.Serializer):
    key = serializers.CharField()
    label = serializers.CharField()
    rag_type = serializers.CharField()


class _RequirementsSerializer(serializers.Serializer):
    llm_slots = _LlmSlotSerializer(many=True)
    knowledge_slots = _KnowledgeSlotSerializer(many=True)
    has_trigger_nodes = serializers.BooleanField()


class ExampleFlowDetailSerializer(ExampleFlowSerializer):
    flow = serializers.JSONField(
        source="canvas_form",
        help_text="The flow entry with every reference to another entry of the file nulled.",
    )
    agents = _AgentSummarySerializer(many=True)
    requirements = _RequirementsSerializer()


class _DefaultLlmConfigIdsSerializer(serializers.Serializer):
    agent = serializers.IntegerField(allow_null=True)
    cdt = serializers.IntegerField(allow_null=True)


class _IndexCandidateSerializer(serializers.Serializer):
    collection_id = serializers.IntegerField()
    collection_name = serializers.CharField()
    rag_id = serializers.IntegerField()
    embedder_name = serializers.CharField(allow_null=True)


class ExampleSaveOptionsSerializer(serializers.Serializer):
    llm_config_ids = serializers.ListField(child=serializers.IntegerField())
    default_llm_config_ids = _DefaultLlmConfigIdsSerializer()
    knowledge = serializers.DictField(
        child=serializers.ListField(child=_IndexCandidateSerializer()),
        help_text="The usable indexes of each knowledge slot, keyed by slot key.",
    )


@extend_schema_field(
    {"oneOf": [{"type": "integer"}, {"type": "string", "enum": [USE_DEFAULT_CHOICE]}]}
)
class ModelChoiceField(serializers.Field):
    """An AI model id, or "use-default" for the organization's default of the slot's role."""

    default_error_messages = {"invalid": f'Expected an AI model id or "{USE_DEFAULT_CHOICE}".'}

    def to_internal_value(self, data):
        if data == USE_DEFAULT_CHOICE or (type(data) is int and data > 0):
            return data
        self.fail("invalid")

    def to_representation(self, value):
        return value


class _KnowledgeChoiceSerializer(serializers.Serializer):
    collection_id = serializers.IntegerField()
    rag_id = serializers.IntegerField()


class SaveExampleAsFlowSerializer(serializers.Serializer):
    """The save body. Needs the example in its context: the slot rules depend on it."""

    name = serializers.CharField(max_length=255)
    label_ids = serializers.ListField(child=serializers.IntegerField(), default=list)
    llm_config = ModelChoiceField(
        required=False,
        help_text=(
            "The model of every LLM slot without an override. Required when the example has "
            "an LLM slot that llm_overrides does not name; otherwise unused."
        ),
    )
    llm_overrides = serializers.DictField(
        child=ModelChoiceField(), default=dict, help_text="Model choices keyed by LLM slot key."
    )
    knowledge = serializers.DictField(
        child=_KnowledgeChoiceSerializer(),
        default=dict,
        help_text="Exactly one index per knowledge slot, keyed by slot key.",
    )

    def validate(self, attrs):
        requirements = self.context["example"].requirements
        llm_slot_keys = {slot.key for slot in requirements.llm_slots}
        knowledge_slot_keys = {slot.key for slot in requirements.knowledge_slots}
        errors = {}
        if llm_slot_keys - set(attrs["llm_overrides"]) and "llm_config" not in attrs:
            errors["llm_config"] = ["This field is required."]
        unknown_override_keys = sorted(set(attrs["llm_overrides"]) - llm_slot_keys)
        if unknown_override_keys:
            errors["llm_overrides"] = [
                f"Not an LLM slot of this example: {', '.join(unknown_override_keys)}."
            ]
        missing_slot_keys = sorted(knowledge_slot_keys - set(attrs["knowledge"]))
        extra_slot_keys = sorted(set(attrs["knowledge"]) - knowledge_slot_keys)
        if missing_slot_keys:
            errors["knowledge"] = [f"Choose an index for: {', '.join(missing_slot_keys)}."]
        elif extra_slot_keys:
            errors["knowledge"] = [
                f"Not a knowledge slot of this example: {', '.join(extra_slot_keys)}."
            ]
        if errors:
            raise serializers.ValidationError(errors)
        return attrs


class SavedExampleSerializer(serializers.Serializer):
    flow_id = serializers.IntegerField()
    name = serializers.CharField()
    needs_environment_build = serializers.BooleanField()
