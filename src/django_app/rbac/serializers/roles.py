from rest_framework import serializers

from rbac.access.entity_permissions.registry import ENTITY_PERMISSION_KINDS
from rbac.serializers.permissions import RoleResponseSerializer


class RolePermissionInputSerializer(serializers.Serializer):
    resource_type = serializers.CharField()
    actions = serializers.ListField(child=serializers.CharField(), allow_empty=True)
    auto_grant_new_entities = serializers.BooleanField(
        required=False,
        help_text=(
            "Whether the Default Actions apply to items other roles create. Only for "
            "resource types with per-item rules that have this setting; left out, the "
            "stored value stays."
        ),
    )


class _EntityPermissionChangeInputSerializer(serializers.Serializer):
    """One change of the role's own rule on one item."""

    entity_kind = serializers.ChoiceField(choices=list(ENTITY_PERMISSION_KINDS))
    entity_id = serializers.IntegerField()
    actions = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=True,
        allow_null=True,
        help_text=(
            "The actions the rule holds; an empty list is a rule with no actions, which "
            "hides the item. null removes the rule, so the item follows the Default "
            "Actions again."
        ),
    )
    include_inside = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Only on a folder with `actions` null: also remove every own rule of the role "
            "on the items inside the folder, those the caller cannot view included. An "
            "item listed on its own keeps its own change."
        ),
    )


class _RemoveActionsEverywhereInputSerializer(serializers.Serializer):
    """Actions to take out of every own rule of the role on one kind of item."""

    entity_kind = serializers.ChoiceField(choices=list(ENTITY_PERMISSION_KINDS))
    actions = serializers.ListField(
        child=serializers.CharField(),
        allow_empty=False,
        help_text=(
            "At least one. Taken out of every own rule of the role on the kind's items, "
            "those the caller cannot view included; items in the recycle bin keep their "
            "rules. Taking out `read` takes out every action except `create` on a folder "
            "rule (a drop box): the rules stay, with no actions if need be. An item listed "
            "in `entity_permission_changes` keeps its own change."
        ),
    )


class RoleWriteSerializer(serializers.Serializer):
    """Create/update body. `org_id` is required on create, absent on
    update (the role's org is derived from the row). Validation of names,
    reserved words, and applicable actions is performed by
    RoleValidationService, not here — this serializer is the Swagger shape
    and a light structural contract."""

    org_id = serializers.IntegerField(required=False)
    name = serializers.CharField(required=False)
    description = serializers.CharField(required=False, allow_null=True, allow_blank=True)
    permissions = RolePermissionInputSerializer(many=True, required=False)
    entity_permission_changes = _EntityPermissionChangeInputSerializer(many=True, required=False)
    remove_actions_everywhere = _RemoveActionsEverywhereInputSerializer(many=True, required=False)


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
            "copy into another organization, which gets Default Actions and new-items "
            "settings only."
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
