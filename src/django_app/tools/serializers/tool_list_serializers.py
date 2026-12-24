import re

from rest_framework import serializers

from tools.services.tool_list_service import (
    UNUSED,
    ToolListQuery,
    ToolSortOrder,
    ToolType,
    UsageBucket,
)


def _split(value: str) -> list[str]:
    return [part for part in (piece.strip() for piece in value.split(",")) if part]


def _choices(value: str, allowed: set[str], what: str) -> list[str]:
    parts = _split(value)
    unknown = sorted(set(parts) - allowed)
    if unknown:
        raise serializers.ValidationError(f"Unknown {what}: {', '.join(unknown)}.")
    return parts


class ToolListQuerySerializer(serializers.Serializer):
    """The query string of GET /api/tool-list/; comma-separated lists for type, usage and labels."""

    search = serializers.CharField(required=False, allow_blank=True, default="")
    type = serializers.CharField(required=False, allow_blank=True, default="")
    usage = serializers.CharField(required=False, allow_blank=True, default="")
    labels = serializers.CharField(required=False, allow_blank=True, default="")
    unlabeled = serializers.BooleanField(required=False, default=False)
    sort = serializers.ChoiceField(choices=ToolSortOrder.choices, default=ToolSortOrder.DEFAULT)

    def validate_type(self, value: str) -> list[str]:
        return _choices(value, set(ToolType.values), "type")

    def validate_usage(self, value: str) -> list[str]:
        parts = _choices(value, {*UsageBucket.values, UNUSED}, "usage")
        if UNUSED in parts and len(parts) > 1:
            raise serializers.ValidationError(f"'{UNUSED}' cannot be combined with usage buckets.")
        return parts

    def validate_labels(self, value: str) -> list[int]:
        parts = _split(value)
        # ASCII only: str.isdigit() accepts "²", which int() then rejects.
        if not all(re.fullmatch(r"[0-9]+", part) for part in parts):
            raise serializers.ValidationError("Labels must be comma-separated label ids.")
        return [int(part) for part in parts]

    def validate(self, attrs):
        if attrs["unlabeled"] and attrs["labels"]:
            raise serializers.ValidationError(
                {"unlabeled": "'unlabeled' cannot be combined with 'labels'."}
            )
        return attrs

    def to_query(self) -> ToolListQuery:
        data = self.validated_data
        return ToolListQuery(
            search=data["search"],
            types=data["type"],
            usage=data["usage"],
            label_ids=data["labels"],
            unlabeled=data["unlabeled"],
            sort=ToolSortOrder(data["sort"]),
        )


class ToolListUsageSerializer(serializers.Serializer):
    agent_surface = serializers.IntegerField()
    shared_surface = serializers.IntegerField()
    inline_surface = serializers.IntegerField()


class ToolSettingVariableSerializer(serializers.Serializer):
    name = serializers.CharField()
    type = serializers.CharField(allow_null=True)
    description = serializers.CharField(allow_null=True, allow_blank=True)
    input_type = serializers.CharField()
    required = serializers.BooleanField(allow_null=True)
    default_value = serializers.JSONField(allow_null=True)


class ToolListItemSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=["custom", "mcp"])
    id = serializers.IntegerField()
    name = serializers.CharField()
    description = serializers.CharField(allow_blank=True)
    built_in = serializers.BooleanField()
    labels = serializers.ListField(
        child=serializers.IntegerField(), help_text="The active organization's label ids."
    )
    built_in_labels = serializers.ListField(child=serializers.IntegerField())
    uses_secrets = serializers.BooleanField(
        help_text="The Python tool's code links a secret; always false for MCP."
    )
    updated_at = serializers.DateTimeField()
    usage = ToolListUsageSerializer()
    setting_variables = ToolSettingVariableSerializer(
        many=True, help_text="The user_input and mixed variables of a Python tool; [] for MCP."
    )
    entity_actions_allowed = serializers.ListField(
        child=serializers.CharField(), help_text="The caller's permissions on the tool."
    )
    copy_blocked_reason = serializers.CharField(
        allow_null=True,
        help_text="Why the caller may not copy the tool: a secret it uses lacks the caller's "
        "Use. Null when the caller may.",
    )
