from ai_models.models import LLMConfig
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from tables.models.flow_assistant_models import (
    FlowAssistant,
    FlowAssistantConversation,
    FlowAssistantMessage,
)


class FlowAssistantSerializer(serializers.ModelSerializer):
    """Read + write serializer for FlowAssistant config."""

    system_prompt_preview = serializers.SerializerMethodField()
    llm_config = OrgScopedPrimaryKeyRelatedField(
        queryset=LLMConfig.objects.all(), required=False, allow_null=True
    )

    class Meta:
        model = FlowAssistant
        fields = [
            "id",
            "llm_config",
            "system_prompt_preview",
            "updated_at",
        ]
        read_only_fields = ["id", "updated_at", "system_prompt_preview"]

    def get_system_prompt_preview(self, instance: FlowAssistant) -> str:
        from tables.services.flow_assistant import FlowAssistantService

        return FlowAssistantService().build_system_prompt(
            instance, EntityPermissionResolver.for_request(self.context["request"])
        )


class FlowAssistantConversationSerializer(serializers.ModelSerializer):
    """Read serializer for FlowAssistantConversation (full history)."""

    messages = serializers.SerializerMethodField()

    class Meta:
        model = FlowAssistantConversation
        fields = [
            "id",
            "flow_assistant",
            "user",
            "title",
            "messages",
            "started_at",
            "last_message_at",
        ]
        read_only_fields = [
            "id",
            "flow_assistant",
            "user",
            "title",
            "started_at",
            "last_message_at",
        ]

    def get_messages(self, instance: FlowAssistantConversation) -> list[dict]:
        """Synthesize the message list from FlowAssistantMessage rows.

        Builds dicts matching the legacy shape so the frontend wire format is
        unchanged. Only includes keys that are truthy — matches the original
        JSONField behaviour where absent keys simply weren't stored. The system prompt
        row is left out: it may describe items its owner can no longer view.
        """
        result = []
        for row in instance.message_rows.all():
            if row.role == FlowAssistantMessage.ROLE_SYSTEM:
                continue
            msg: dict = {"role": row.role, "content": row.content}
            if row.role == "assistant":
                if row.tool_calls is not None:
                    msg["tool_calls"] = row.tool_calls
                if row.ef_tables is not None:
                    msg["ef_tables"] = row.ef_tables
                if row.action_message is not None:
                    msg["action_message"] = row.action_message
                if row.interrupted:
                    msg["interrupted"] = True
            elif row.role == "tool":
                if row.tool_call_id is not None:
                    msg["tool_call_id"] = row.tool_call_id
                if row.name is not None:
                    msg["name"] = row.name
            elif row.role in ("system", "user"):
                if row.tool_calls is not None:
                    msg["tool_calls"] = row.tool_calls
            result.append(msg)
        return result


class SessionSummarySerializer(serializers.ModelSerializer):
    """Lightweight session list row — no messages payload."""

    message_count = serializers.IntegerField(read_only=True)

    class Meta:
        model = FlowAssistantConversation
        fields = [
            "id",
            "title",
            "started_at",
            "last_message_at",
            "message_count",
        ]


class _ConversationOwnerSerializer(serializers.Serializer):
    """The conversation's owner and the org they used the assistant in (the flow's org).

    `organization_id` and `organization_name` are annotations the audit view adds.
    """

    user_id = serializers.IntegerField()
    user_email = serializers.EmailField(source="user.email")
    organization_id = serializers.IntegerField()
    organization_name = serializers.CharField()


class AuditConversationSerializer(serializers.ModelSerializer):
    """Full conversation row for the superadmin audit endpoint."""

    message_count = serializers.IntegerField(read_only=True)
    user = _ConversationOwnerSerializer(source="*", read_only=True)

    class Meta:
        model = FlowAssistantConversation
        fields = [
            "id",
            "user",
            "flow_assistant",
            "title",
            "started_at",
            "last_message_at",
            "deleted_at",
            "message_count",
        ]


class StartConversationSerializer(serializers.Serializer):
    """Empty body — signals the intent to start a new conversation."""


class SendMessageSerializer(serializers.Serializer):
    """Body for the send-message endpoint."""

    message = serializers.CharField(required=True, max_length=8000)
