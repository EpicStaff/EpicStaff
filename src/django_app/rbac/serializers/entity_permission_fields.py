"""What the caller may do on an item, told next to the item itself."""

from rest_framework import serializers
from rest_framework.fields import SkipField

from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission

# What a shared built-in item offers at most: it can be seen and exported, nothing else.
_SHARED_ITEM_ACTIONS = int(Permission.READ | Permission.EXPORT)


class _EntityActionsAllowedField(serializers.ListField):
    """The codes of the caller's actions on the item, read from `entity_permissions_mask`."""

    child = serializers.CharField()

    def __init__(self):
        super().__init__(read_only=True)

    def get_attribute(self, instance) -> list[str]:
        mask = getattr(instance, _MASK_ANNOTATION, None)
        if mask is None:
            # Not a row of the access query: left out, never asked of the database per row.
            raise SkipField()
        if instance.org_id is None:
            # A shared built-in item belongs to no organization: it is never changed or
            # deleted through one, whatever the role's Default Actions hold.
            mask &= _SHARED_ITEM_ACTIONS
        resolver = EntityPermissionResolver.for_request(self.context["request"])
        return resolver.actions_allowed(kind_for_model(type(instance)), mask)


class EntityActionsAllowedSerializerMixin:
    """Expose the caller's actions on the rendered item as read-only `entity_actions_allowed`.

    For the serializer of a kind's item (`ENTITY_PERMISSION_KINDS`). The actions are the
    ones `EntityPermissionQuerysetMixin` put on the row, so rendering adds no query. An
    item that did not come through that queryset (one just created, one nested in
    another item) is rendered without the field.
    """

    def get_fields(self):
        fields = super().get_fields()
        fields["entity_actions_allowed"] = _EntityActionsAllowedField()
        return fields
