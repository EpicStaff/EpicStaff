"""A reference from one item to another, checked on the item it points at."""

from collections.abc import Sequence
from functools import cached_property

from django.core.exceptions import FieldDoesNotExist
from django.db.models import Model, Q
from django.db.models.manager import BaseManager
from rest_framework import serializers
from rest_framework.fields import get_attribute
from rest_framework.relations import ManyRelatedField

from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from rbac.scoping.fields import _warn_missing_request


def _persisted_ids(holder, hops: Sequence[str]) -> frozenset:
    """Return the pks reached from `holder` along `hops`, as stored now.

    A related manager on the way stands for each of its rows, and is read through
    `.all()` so a prefetch answers it. The last hop of a foreign key is read off its
    id column, so the item itself is never loaded.
    """
    if holder is None:
        return frozenset()
    if isinstance(holder, BaseManager):
        return frozenset().union(*(_persisted_ids(row, hops) for row in holder.all()))
    if not hops:
        return frozenset({getattr(holder, "pk", holder)})
    hop, *further_hops = hops
    if not further_hops and isinstance(holder, Model):
        try:
            model_field = holder._meta.get_field(hop)
        except FieldDoesNotExist:
            model_field = None
        if model_field is not None and model_field.concrete and model_field.is_relation:
            linked_id = getattr(holder, model_field.attname)
            return frozenset() if linked_id is None else frozenset({linked_id})
    # Read as DRF reads a field's source: a mapping by key, a missing related row as None.
    return _persisted_ids(get_attribute(holder, [hop]), further_hops)


class EntityPermissionRelatedField(serializers.PrimaryKeyRelatedField):
    """A reference to an item of a kind, accepted when the caller may start referencing it.

    Starting to reference an item needs View on it and `action`; by default the kind's
    `reference_action`. The value the saved row holds now is accepted as it is: an
    unchanged reference keeps saving after the caller lost access to its item.

    An item the caller cannot view is refused in the field's words for an id that does
    not exist (400), exactly like a missing item or one of another organization. An item
    the caller can view and lacks `action` on is refused with `EntityPermissionDeniedError`
    (403), which names it.

    The lookup is the one query the field always ran, now carrying the caller's actions:
    a reference adds no query. The value the row holds now is read from the root
    serializer's instance through the sources of the fields on the way, so a nested
    serializer (a surface's tools, a node's inline surface) needs no hook. Without a
    request in the context the field accepts nothing.

    Args:
        kind: Code of the kind of the referenced item (`EntityPermissionKind.code`).
        action: Action needed on a newly referenced item, besides View.
    """

    def __init__(self, *, kind: str, action: Permission | None = None, **kwargs):
        self._kind = kind_for(kind)
        self._action = Permission.READ | (self._kind.reference_action if action is None else action)
        kwargs.setdefault("queryset", self._kind.model._default_manager.all())
        super().__init__(**kwargs)

    def get_queryset(self):
        queryset = super().get_queryset()
        request = self.context.get("request")
        if request is None:
            _warn_missing_request(self)
            return queryset.none()
        resolver = EntityPermissionResolver.for_request(request)
        viewable = resolver.accessible(self._kind).values("pk")
        return resolver.with_actions(self._kind, queryset).filter(
            Q(pk__in=viewable) | Q(pk__in=self._referenced_now)
        )

    def to_internal_value(self, data):
        item = super().to_internal_value(data)
        action = int(self._action)
        is_new = item.pk not in self._referenced_now
        if is_new and getattr(item, _MASK_ANNOTATION) & action != action:
            # The refusal names the item, so it is built where every refusal is built.
            EntityPermissionResolver.for_request(self.context["request"]).assert_can(
                self._kind,
                [item.pk],
                self._action,
                not_found=serializers.ValidationError(
                    self.error_messages["does_not_exist"].format(pk_value=data),
                    code="does_not_exist",
                ),
            )
        return item

    @cached_property
    def _referenced_now(self) -> frozenset:
        """The pks the saved row links to through this field; read once per field."""
        # Climb to the serializer holding the saved row, collecting the source of
        # every field on the way. A child of a list holds no source of its own: it
        # stands for each row of the list.
        hops: list[str] = []
        node = self
        while node.parent is not None:
            if not isinstance(node.parent, (ManyRelatedField, serializers.ListSerializer)):
                hops[:0] = node.source_attrs
            node = node.parent
        instance = getattr(node, "instance", None)
        if not isinstance(instance, Model):
            return frozenset()
        return _persisted_ids(instance, hops)
