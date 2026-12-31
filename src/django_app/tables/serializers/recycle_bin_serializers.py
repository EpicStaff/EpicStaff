"""Response shapes of the recycle-bin endpoints."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers
from tables.services.recycle_bin.presentation import NO_ACCESS


class BinContentSerializer(serializers.Serializer):
    # Decision-table nodes allow a blank node_name.
    name = serializers.CharField(allow_blank=True)
    kind = serializers.CharField(
        help_text="A frontend NodeType value for flow nodes; otherwise surface, python_tool, mcp_tool, "
        "knowledge_source, file, folder or document."
    )


class HiddenContentsSerializer(serializers.Serializer):
    kind = serializers.CharField(help_text="A content kind, as `contents[].kind`")
    count = serializers.IntegerField(min_value=1)


class ContentCountSerializer(serializers.Serializer):
    kind = serializers.CharField(help_text="A content kind, as `contents[].kind`")
    count = serializers.IntegerField(min_value=1)


_HIDDEN_CONTENTS_HELP = (
    "What a restore brings back that the user may not see the names of (no READ on its "
    "resource type, e.g. an agent's surfaces without surfaces:read): how many of each kind. "
    "Counted in `contents_total`, never listed in `contents`"
)


class RecycleBinContentsSerializer(serializers.Serializer):
    """One binned item's contents for "Show all": up to 5,000 (the list sends at most 100).

    `contents_total` is the full count, so a longer list can say how many more there are.
    """

    contents = BinContentSerializer(many=True)
    hidden_contents = HiddenContentsSerializer(many=True, help_text=_HIDDEN_CONTENTS_HELP)
    contents_total = serializers.IntegerField()


# The user summary every authorship field renders (rbac UserSummarySerializer).
_USER_SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "integer"},
        "display_name": {"type": "string", "nullable": True},
        "avatar_url": {"type": "string", "nullable": True},
    },
    "required": ["id", "display_name", "avatar_url"],
}


@extend_schema_field(
    {
        "oneOf": [{"type": "string"}, {"type": "integer"}, _USER_SUMMARY_SCHEMA],
        "nullable": True,
    }
)
class BinDetailValueField(serializers.JSONField):
    """A detail's value: text, a date, a size or a user summary, per the detail's `format`."""


class BinDetailSerializer(serializers.Serializer):
    label = serializers.CharField()
    value = BinDetailValueField(
        allow_null=True,
        help_text="Text (`text`, `notice`), an ISO 8601 date (`date`), a size in bytes (`size`) "
        "or a user summary {id, display_name, avatar_url} (`user`); null when the field is "
        "empty or, for `user`, the user is unknown. A `text` line that names an item the user "
        f"may not read (e.g. a surface's owner agent without agents:read) says `{NO_ACCESS}`",
    )
    format = serializers.ChoiceField(
        choices=["text", "date", "size", "notice", "user"],
        help_text="How to show `value`; `notice` is text the UI highlights",
    )


class RecycleBinEntrySerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    deleted_at = serializers.DateTimeField()
    days_left = serializers.IntegerField()
    details = BinDetailSerializer(
        many=True,
        help_text='Basic info about the item: always "Created by" and "Deleted by" first '
        "(format `user`), then the tab's fields. Every line is sent, null when empty",
    )
    contents = BinContentSerializer(
        many=True, help_text="What a restore brings back with it (at most 100)"
    )
    hidden_contents = HiddenContentsSerializer(many=True, help_text=_HIDDEN_CONTENTS_HELP)
    contents_total = serializers.IntegerField(
        help_text="How many items a restore brings back with it in all, hidden ones included"
    )
    contents_counts = ContentCountSerializer(
        many=True,
        help_text="`contents_total` per kind, hidden ones included: one per kind the item has, "
        "in the tab's content order (a flow's node kinds, then `flow_version`; in storage, "
        "`file`, then `folder`). Lets a tab show a flow's nodes and versions apart. Sums to "
        "`contents_total`; empty when it is 0",
    )
    owner_in_bin = serializers.BooleanField(
        help_text="True when the item's owner (a flow version's flow, a surface's agent) is in "
        "the recycle bin too, so a restore brings the item back without it: a flow version "
        "then comes back in a new flow. False for an item without an owner"
    )
    owner_id = serializers.IntegerField(
        allow_null=True,
        help_text="The id of the item's owner (a flow version's flow, a surface's owner agent), "
        "whether that owner is live or in the recycle bin. Items of one owner share it, so a "
        "bulk restore can tell apart two binned flows of the same name. Null for an item "
        "without an owner (every storage entry) or whose owner link is empty",
    )
    missing_custom_libraries = serializers.ListField(
        child=serializers.CharField(),
        default=list,
        help_text="Virtual environments only: the custom libraries the environment installs that "
        "were deleted since. A restore brings it back without them. Empty for every other item",
    )


class RecycleBinPageSerializer(serializers.Serializer):
    """Response of GET /api/<resource>/recycle-bin/ (limit/offset paging)."""

    count = serializers.IntegerField()
    next = serializers.URLField(allow_null=True)
    previous = serializers.URLField(allow_null=True)
    results = RecycleBinEntrySerializer(many=True)


class CreatedFlowSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()


class RestoreResultSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    renamed_from = serializers.CharField(allow_null=True)
    links_restored = serializers.BooleanField(
        help_text="True when what used the item is connected to it again (it kept its links "
        "in the bin); false when the links were removed on delete and don't come back"
    )
    created_flow = CreatedFlowSerializer(
        allow_null=True,
        help_text="The flow a flow version came back in when its own flow is in the recycle "
        "bin: made from the first version of that flow that comes back in the request (the "
        "newest, unless its restore is refused), shared by its other versions there. Null "
        "otherwise",
    )


class RecycleBinSettingsSerializer(serializers.Serializer):
    retention_days = serializers.IntegerField()


class RecycleBinBulkRequestSerializer(serializers.Serializer):
    """Either the selected `ids` or `all: true` for every item in the bin."""

    ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1), min_length=1, max_length=100, required=False
    )
    all = serializers.BooleanField(required=False, default=False)

    def validate(self, attrs):
        if bool(attrs.get("ids")) == attrs["all"]:
            raise serializers.ValidationError("Send either `ids` or `all: true`.")
        return attrs


class RecycleBinBulkFailureSerializer(serializers.Serializer):
    id = serializers.IntegerField()
    name = serializers.CharField()
    message = serializers.CharField()


class RecycleBinBulkRestoreResponseSerializer(serializers.Serializer):
    restored = RestoreResultSerializer(many=True)
    failed = RecycleBinBulkFailureSerializer(many=True)


class RecycleBinBulkPurgeResponseSerializer(serializers.Serializer):
    purged = serializers.ListField(child=serializers.IntegerField())
    failed = RecycleBinBulkFailureSerializer(many=True)


class RecycleBinEmptyFailureSerializer(RecycleBinBulkFailureSerializer):
    source = serializers.CharField(help_text="The bin the item was in, e.g. `flow` or `secret`.")


class RecycleBinEmptyResponseSerializer(serializers.Serializer):
    purged_count = serializers.IntegerField(help_text="How many items were deleted for good.")
    failed = RecycleBinEmptyFailureSerializer(many=True)
    remaining = serializers.IntegerField(
        help_text=(
            "Items still in the bins: call again while it goes down. One call purges for "
            "a limited time, so a large bin takes several."
        )
    )
