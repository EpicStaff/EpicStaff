from rest_framework import serializers

from rbac.access.entity_permissions.kinds import FlatEntityPermissionKind
from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS

_SOURCES = ("own", "inherited", "default_actions")


class _RoleItemsQuerySerializer(serializers.Serializer):
    org_id = serializers.IntegerField(
        min_value=1,
        required=False,
        help_text=(
            "The organization to list a built-in role's items in; required for a built-in "
            "role, ignored for a custom role, which is listed in its own organization."
        ),
    )


class RoleEntityPermissionsQuerySerializer(_RoleItemsQuerySerializer):
    """Query of the items of one kind with a role's actions."""

    entity_kind = serializers.CharField(
        allow_blank=True,
        help_text="The kind of item to list: flow, agent, python_tool, mcp_tool, "
        "knowledge_source or secret. Files are listed by entity-permissions/files/.",
    )
    search = serializers.CharField(
        required=False, allow_blank=True, default="", help_text="Part of the item's name."
    )

    def validate_entity_kind(self, code: str):
        kind = ENTITY_PERMISSION_KINDS.get(code)
        if kind is None:
            known_codes = ", ".join(ENTITY_PERMISSION_KINDS)
            raise serializers.ValidationError(f"Unknown kind. Known kinds: {known_codes}.")
        # A kind with a hierarchy is listed one level at a time, where its rows are inherited.
        if not isinstance(kind, FlatEntityPermissionKind):
            raise serializers.ValidationError(
                "Listed through entity-permissions/files/, one folder at a time."
            )
        return kind


class RoleFileEntityPermissionsQuerySerializer(_RoleItemsQuerySerializer):
    """Query of one folder of a role's file tree."""

    parent_path = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        trim_whitespace=False,
        help_text='The folder to list, as storage holds it: no leading "/"; "" is the root.',
    )

    def validate_parent_path(self, path: str) -> str:
        if path.startswith("/"):
            raise serializers.ValidationError('A stored path never starts with "/".')
        return path


class RoleEntityPermissionRowSerializer(serializers.Serializer):
    """One item with the actions of the role being edited."""

    entity_id = serializers.IntegerField()
    name = serializers.CharField()
    actions = serializers.ListField(
        child=serializers.CharField(), help_text="What the role holds on the item."
    )
    source = serializers.ChoiceField(
        choices=_SOURCES,
        help_text=(
            "Where `actions` come from: the role's own rule on the item, the rule of a "
            "folder above it (files only), or the role's Default Actions."
        ),
    )
    editable_actions = serializers.ListField(
        child=serializers.CharField(),
        help_text=(
            "The actions the caller may turn on in an own rule of this item: their own "
            "actions on it. Empty for a built-in role."
        ),
    )


class RoleFileEntityPermissionRowSerializer(RoleEntityPermissionRowSerializer):
    """One file or folder with the actions of the role being edited."""

    path = serializers.CharField()
    item_type = serializers.ChoiceField(choices=("file", "folder"))
    inherited_from = serializers.CharField(
        allow_null=True,
        help_text="The folder whose rule gives `actions`, when `source` is inherited.",
    )
    items_inside_differ = serializers.BooleanField(
        help_text=(
            "A folder holds an item the caller can view whose own rule gives other actions "
            "than the folder has."
        )
    )
    own_rules_inside = serializers.IntegerField(
        help_text=(
            "How many own rules the role has on the items inside a folder, those the caller "
            "cannot view included: what a reset with `include_inside` removes besides the "
            "folder's own rule. 0 for a file."
        )
    )


class RoleEntityPermissionListSerializer(serializers.Serializer):
    """A page of the items of one kind with a role's actions."""

    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = RoleEntityPermissionRowSerializer(many=True)


class RoleFileEntityPermissionListSerializer(serializers.Serializer):
    """The files and folders directly in one folder, with a role's actions."""

    results = RoleFileEntityPermissionRowSerializer(many=True)


class RoleAccessChangeSummarySerializer(serializers.Serializer):
    """What a role save would change: PATCH /api/admin/roles/{id}/?dry_run=true."""

    changed = serializers.BooleanField(help_text="Whether anything stored would differ.")
    summary = serializers.ListField(
        child=serializers.CharField(),
        source="lines",
        help_text=(
            "One line per change, then how many items gain or lose each action; items the "
            "caller cannot view are only counted."
        ),
    )
