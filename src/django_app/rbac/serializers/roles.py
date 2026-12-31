from rest_framework import serializers

from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.serializers.permissions import RoleResponseSerializer


class RolePermissionInputSerializer(serializers.Serializer):
    resource_type = serializers.CharField()
    actions = serializers.ListField(child=serializers.CharField(), allow_empty=True)


class _EntityPermissionChangeInputSerializer(serializers.Serializer):
    """One change of the role's own rule on one item."""

    entity_kind = serializers.ChoiceField(choices=list(ENTITY_PERMISSION_KINDS))
    entity_id = serializers.IntegerField()
    actions = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=True,
        allow_null=True,
        help_text=(
            "The permissions the item holds; an empty list is no permissions, which hides "
            "the item. null resets the item to the role's permissions for new items after "
            "the save (a file or folder: to what it inherits). A rule is stored only where "
            "the permissions differ from that."
        ),
    )
    include_inside = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Only on a folder: also remove every own rule of the role on the items inside "
            "the folder that the caller can view, those in the recycle bin that a restore "
            "puts inside it judged as if restored. Those items then follow the folder, "
            "which gets `actions` (null: what it inherits). A rule on an item the caller "
            "cannot view is not removed by the reset; like any rule, it is dropped once it "
            "holds exactly what the item then inherits, which changes no permission. An "
            "item listed on its own keeps its own change."
        ),
    )


class _GiveActionsEverywhereInputSerializer(serializers.Serializer):
    """Permissions to give every stored item of one kind."""

    entity_kind = serializers.ChoiceField(choices=list(ENTITY_PERMISSION_KINDS))
    actions = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False,
        help_text=(
            "At least one. Given to every stored item of the kind, those the caller "
            "cannot view or in the recycle bin included. A permission an item cannot hold "
            "is left out for that item (on files `create` reaches folders only). Must hold "
            "`read` whenever it holds another permission, else 400, judged on this list "
            "alone; on files `create` alone is allowed (a drop box). Refused for a built-in "
            "role. An item listed in `entity_permission_changes`, and every item inside a "
            "folder listed there with `include_inside` that the caller can view, keeps its "
            "own change."
        ),
    )


class _RemoveActionsEverywhereInputSerializer(serializers.Serializer):
    """Permissions to take out of every stored item of one kind."""

    entity_kind = serializers.ChoiceField(choices=list(ENTITY_PERMISSION_KINDS))
    actions = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False,
        help_text=(
            "At least one. Taken out of every stored item of the kind, with a rule or "
            "not, those the caller cannot view or in the recycle bin included. Taking out "
            "`read` takes out every permission except `create` on a folder (a drop box). An "
            "item listed in `entity_permission_changes`, and every item inside a folder "
            "listed there with `include_inside` that the caller can view, keeps its own "
            "change."
        ),
    )


class RoleWriteSerializer(serializers.Serializer):
    """Create/update body. `org_id` is required on create, absent on
    update (the role's org is derived from the row). Validation of names,
    reserved words, and applicable permissions is performed by
    RoleValidationService, not here — this serializer is the Swagger shape
    and a light structural contract."""

    org_id = serializers.IntegerField(required=False)
    name = serializers.CharField(required=False)
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    permissions = RolePermissionInputSerializer(many=True, required=False)
    entity_permission_changes = _EntityPermissionChangeInputSerializer(many=True, required=False)
    give_actions_everywhere = _GiveActionsEverywhereInputSerializer(many=True, required=False)
    remove_actions_everywhere = _RemoveActionsEverywhereInputSerializer(many=True, required=False)
    keep_existing_item_actions = serializers.BooleanField(
        required=False,
        help_text=(
            "What the existing items do with a permission `permissions` removes from a "
            "resource type with per-item rules (flows, agents, tools, knowledge sources, "
            "secrets, files). true: they keep it (an item without a rule gets one holding "
            "the permissions it had). false: it is removed from every existing item of the "
            "type, those the caller cannot view or in the recycle bin included, as "
            "`remove_actions_everywhere` does. Left out while `permissions` removes such a "
            "permission: 400 on `permissions`, unless `remove_actions_everywhere` removes "
            "those permissions from every kind of the type in the same request. Never needed "
            "to add permissions, nor on create."
        ),
    )


class RoleDuplicateSerializer(serializers.Serializer):
    """Body of POST /api/admin/roles/{id}/duplicate/: the Swagger shape; RoleValidationService validates."""

    name = serializers.CharField()
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    org_id = serializers.IntegerField(
        required=False,
        help_text=(
            "The organization the copy goes to. Left out, the source role's own; required "
            "for a built-in source role."
        ),
    )


class RoleDuplicateResponseSerializer(RoleResponseSerializer):
    """The new role, as every role write answers, and whether its own rules on items were copied."""

    entity_permissions_copied = serializers.BooleanField(
        help_text=(
            "True when the source's own rules on items were copied: the copy is in the "
            "source's organization, or the source is built-in and has none. False for a "
            "copy into another organization, which gets the permissions for new items "
            "only."
        )
    )

    def to_representation(self, instance):
        return {
            **super().to_representation(instance),
            "entity_permissions_copied": instance._entity_permissions_copied,
        }


class RoleListResponseSerializer(serializers.Serializer):
    """Envelope returned by GET /api/admin/roles/ — the paginated custom
    roles (`results`) plus the always-present built-in templates."""

    count = serializers.IntegerField()
    next = serializers.CharField(allow_null=True)
    previous = serializers.CharField(allow_null=True)
    results = RoleResponseSerializer(many=True)
    built_in_roles = RoleResponseSerializer(many=True)


class RoleDeleteResultSerializer(serializers.Serializer):
    """Response of a real DELETE /api/admin/roles/{id}/."""

    reassigned_count = serializers.IntegerField()


class AffectedRoleUserSerializer(serializers.Serializer):
    """A member who would be reassigned to the built-in Viewer role if the
    role were deleted."""

    user_id = serializers.IntegerField()
    email = serializers.EmailField()
    display_name = serializers.CharField(allow_null=True)


class RoleDeletePreviewSerializer(serializers.Serializer):
    """Response of DELETE /api/admin/roles/{id}/?dry_run=true (no mutation)."""

    role_id = serializers.IntegerField()
    assigned_count = serializers.IntegerField()
    affected_users = AffectedRoleUserSerializer(many=True)
