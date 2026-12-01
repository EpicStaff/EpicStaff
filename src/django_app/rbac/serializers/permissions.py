from rest_framework import serializers

from rbac.access.bitmask import bitmask_to_actions
from rbac.access.catalog import applicable_actions_for
from rbac.access.entity_permissions.registry import _has_auto_grant
from rbac.models.enums import BuiltInRole


class CatalogActionSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    bit = serializers.IntegerField()


class RecommendedPermissionSerializer(serializers.Serializer):
    resource_type = serializers.CharField()
    action = serializers.CharField()


class CatalogResourceTypeSerializer(serializers.Serializer):
    code = serializers.CharField()
    label = serializers.CharField()
    group = serializers.CharField()
    description = serializers.CharField()
    applicable_actions = serializers.ListField(child=serializers.CharField())
    platform_actions = serializers.ListField(child=serializers.CharField())
    recommended_with = serializers.DictField(child=RecommendedPermissionSerializer(many=True))
    entity_actions = serializers.ListField(child=serializers.CharField())


class CatalogResponseSerializer(serializers.Serializer):
    actions = CatalogActionSerializer(many=True)
    resource_types = CatalogResourceTypeSerializer(many=True)


class RolePermissionEntrySerializer(serializers.Serializer):
    resource_type = serializers.CharField()
    actions = serializers.ListField(child=serializers.CharField())
    auto_grant_new_entities = serializers.BooleanField(
        required=False,
        help_text=(
            "Whether the Default Actions apply to items other roles create. Present only "
            "on resource types that have this setting."
        ),
    )


class RoleResponseSerializer(serializers.Serializer):
    """Renders Role with the attributes RoleManagementService attaches —
    `_perm_rows`, `_assigned_count`, `_assigned_by_org`, `_effective_org_id`.
    Filters the rows that say nothing from the response so the FE doesn't see
    noise: no Default Actions and the new-items setting left at its default.
    An entry carries `auto_grant_new_entities` only where the resource type has
    that setting, so the entries can be sent back as they were received."""

    id = serializers.IntegerField()
    name = serializers.CharField()
    description = serializers.CharField(allow_null=True)
    is_built_in = serializers.BooleanField()
    scope = serializers.CharField()
    org_id = serializers.IntegerField(allow_null=True)
    org = serializers.DictField(allow_null=True)
    assigned_count = serializers.IntegerField()
    assigned_by_org = serializers.ListField(child=serializers.DictField())
    permissions = RolePermissionEntrySerializer(many=True)

    def to_representation(self, instance):
        return {
            "id": instance.id,
            "name": instance.name,
            "description": instance.description,
            "is_built_in": instance.is_built_in,
            "scope": self._derive_scope(instance),
            "org_id": getattr(instance, "_effective_org_id", instance.org_id),
            "org": self._org_obj(instance),
            "assigned_count": getattr(instance, "_assigned_count", 0),
            "assigned_by_org": getattr(instance, "_assigned_by_org", []),
            "permissions": [
                self._permission_entry(row)
                for row in getattr(instance, "_perm_rows", [])
                if row.permissions != 0 or self._auto_grant_of(row) is False
            ],
        }

    def _permission_entry(self, row) -> dict:
        entry = {
            "resource_type": row.resource_type,
            "actions": bitmask_to_actions(
                row.permissions,
                applicable=applicable_actions_for(row.resource_type),
            ),
        }
        auto_grant = self._auto_grant_of(row)
        if auto_grant is not None:
            entry["auto_grant_new_entities"] = auto_grant
        return entry

    @staticmethod
    def _auto_grant_of(row) -> bool | None:
        """The row's new-items setting; None for a resource type that has none."""
        return row.auto_grant_new_entities if _has_auto_grant(row.resource_type) else None

    @staticmethod
    def _org_obj(role):
        if role.org_id is None:
            return None
        return {"id": role.org_id, "name": role.org.name}

    @staticmethod
    def _derive_scope(role):
        if role.is_built_in and role.org_id is None and role.name == BuiltInRole.SUPERADMIN:
            return "global"
        return "org"


class PermissionsMeResponseSerializer(serializers.Serializer):
    """Permissive shape — `permissions` is either "*" (superadmin) or
    a dict[resource_type, list[action_code]]. drf-spectacular renders
    a union; runtime is duck-typed."""

    org_id = serializers.IntegerField()
    is_superadmin = serializers.BooleanField()
    role = serializers.DictField(allow_null=True)
    permissions = serializers.JSONField()


class MyOrgsPermissionsResponseSerializer(serializers.Serializer):
    """Multi-org capability response. `permissions` per org is
    {resource_type: [action_code]}; the top-level `permissions` is "*"
    for a superadmin session (in which case `orgs` is omitted). A USER API
    key caller always gets `orgs` with the key's org alone and no top-level
    `permissions` -- a superadmin's key too, with `is_superadmin: true`.
    Duck-typed; drf-spectacular renders the union permissively."""

    is_superadmin = serializers.BooleanField()
    permissions = serializers.JSONField(required=False)
    orgs = serializers.ListField(child=serializers.DictField(), required=False)
