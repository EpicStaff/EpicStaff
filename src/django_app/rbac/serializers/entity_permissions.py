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
            "role and for a role being created, ignored for a custom role, which is listed "
            "in its own organization."
        ),
    )


class RoleEntityPermissionsQuerySerializer(_RoleItemsQuerySerializer):
    """Query of the items of one kind with a role's permissions."""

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

    search = serializers.CharField(
        required=False,
        allow_blank=True,
        default="",
        help_text=(
            "Part of the name of a file or folder, anywhere in the tree, ignoring case; not "
            "together with parent_path."
        ),
    )

    def validate_parent_path(self, path: str) -> str:
        if path.startswith("/"):
            raise serializers.ValidationError('A stored path never starts with "/".')
        return path

    def validate(self, attrs: dict) -> dict:
        if attrs["search"] and attrs["parent_path"]:
            raise serializers.ValidationError(
                {"search": "A search covers the whole tree: leave parent_path out."}
            )
        return attrs


class RoleEntityPermissionRowSerializer(serializers.Serializer):
    """One item with the permissions of the role being edited."""

    entity_id = serializers.IntegerField()
    name = serializers.CharField()
    actions = serializers.ListField(
        child=serializers.CharField(), help_text="What the role holds on the item."
    )
    source = serializers.ChoiceField(
        choices=_SOURCES,
        help_text=(
            "Where `actions` come from: own when they differ from what the item inherits "
            "(by value), else the rule of a folder above it (files only) or the role's "
            "permissions for new items."
        ),
    )
    editable_actions = serializers.ListField(
        child=serializers.CharField(),
        help_text=(
            "The permissions the caller may turn on in an own rule of this item: their own "
            "permissions on it. Empty for a built-in role."
        ),
    )


class RoleFileEntityPermissionRowSerializer(RoleEntityPermissionRowSerializer):
    """One file or folder with the permissions of the role being edited."""

    path = serializers.CharField()
    item_type = serializers.ChoiceField(choices=("file", "folder"))
    inherited_from = serializers.CharField(
        allow_null=True,
        help_text="The folder whose rule gives `actions`, when `source` is inherited.",
    )
    items_inside_differ = serializers.BooleanField(
        help_text=(
            "A folder holds an item the caller can view whose own rule gives other permissions "
            "than the folder has."
        )
    )
    own_rules_inside = serializers.IntegerField(
        help_text=(
            "How many own rules the role has on the stored items inside a folder that the "
            "caller can view, whether or not they differ from what the item inherits: what "
            "a reset with `include_inside` removes there besides the folder's own rule, as "
            "far as the caller may know. Rules on items the caller cannot view are not "
            "counted and not removed by the reset; like any rule, such a rule is dropped "
            "once it holds exactly what the item then inherits, which changes no "
            "permission. Rules on items in the recycle bin are not "
            "counted either, though the reset removes those the caller could view once "
            "restored. 0 for a file."
        )
    )


class RoleOwnRuleSummarySerializer(serializers.Serializer):
    """How a role's own rules on one kind differ, over every item the caller can view."""

    rules = serializers.IntegerField(
        help_text=(
            "How many items the caller can view differ from the role's permissions for new "
            "items (a file or folder: from what it inherits), whatever search is listed."
        )
    )
    rules_with_action = serializers.DictField(
        child=serializers.IntegerField(),
        help_text="Per permission code, how many of those items hold it; 0 is left out.",
    )
    rules_without_action = serializers.DictField(
        child=serializers.IntegerField(),
        help_text=(
            "Per permission code, how many of those items can hold it and do not; 0 is left out."
        ),
    )
    has_items_without_rule = serializers.BooleanField(
        help_text=(
            "Some item the caller can view does not differ (files: a top-level item; an "
            "item inside a folder follows that folder)."
        )
    )


class RoleEntityPermissionListSerializer(serializers.Serializer):
    """A page of the items of one kind with a role's permissions."""

    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = RoleEntityPermissionRowSerializer(many=True)
    own_rule_summary = RoleOwnRuleSummarySerializer(
        allow_null=True,
        help_text=(
            "On the first page only; null on later pages, so scrolling does not read the "
            "whole kind again."
        ),
    )


class RoleFileEntityPermissionListSerializer(serializers.Serializer):
    """The files and folders of one folder, or found by a search, with a role's permissions."""

    results = RoleFileEntityPermissionRowSerializer(many=True)
    own_rule_summary = RoleOwnRuleSummarySerializer()
    more_matches = serializers.BooleanField(
        help_text=(
            "More items matched the search than it returns (50, the first by path); "
            "false without a search."
        )
    )


class RoleAccessChangeSummarySerializer(serializers.Serializer):
    """What a role save would change: PATCH /api/admin/roles/{id}/?dry_run=true."""

    changed = serializers.BooleanField(help_text="Whether anything stored would differ.")
    summary = serializers.ListField(
        child=serializers.CharField(),
        source="lines",
        help_text=(
            "One line per change, then how many items gain or lose each permission. A number "
            "counts only the items the caller can view; the others are told as "
            '"some you don\'t have access to".'
        ),
    )
