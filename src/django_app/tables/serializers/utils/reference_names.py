"""Names of the items an object references, shown even when the caller cannot view them."""

from collections.abc import Callable, Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import NamedTuple

from django.db.models.manager import BaseManager
from drf_spectacular.utils import extend_schema_field
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.authorship import RENDER_FOR_NO_PERSON_CONTEXT_KEY
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_fields import _persisted_ids
from rest_framework import serializers
from rest_framework.fields import SkipField, get_attribute
from rest_framework.relations import ManyRelatedField


class _Reference(NamedTuple):
    name: str
    viewable: bool


class _RequestReferences:
    """The referenced items of one request: each item's name, and whether the caller may view it.

    Read from the organization's items, the hidden ones included, once per item for the
    whole request; an id that is no live item of the organization has no entry.
    """

    def __init__(self, request):
        self._resolver = EntityPermissionResolver.for_request(request)
        self._known: dict[str, dict[int, _Reference | None]] = {}

    @classmethod
    def of(cls, request) -> "_RequestReferences":
        references = getattr(request, "_entity_references", None)
        if references is None:
            references = request._entity_references = cls(request)
        return references

    def load(self, kind_code: str, entity_ids: Iterable[int]) -> None:
        """Read, in one query, the items of these ids not read yet in this request."""
        known = self._known.setdefault(kind_code, {})
        # A dict's keys are a set view already: no copy of what is known per call.
        unread = set(entity_ids) - known.keys()
        if not unread:
            return
        kind = kind_for(kind_code)
        rows = (
            self._resolver.with_actions(kind)
            .filter(pk__in=unread)
            .values_list("pk", kind.name_field, _MASK_ANNOTATION)
        )
        known.update(dict.fromkeys(unread))
        viewing = int(Permission.READ)
        for entity_id, name, mask in rows:
            known[entity_id] = _Reference(name, mask & viewing == viewing)

    def get(self, kind_code: str, entity_id: int) -> _Reference | None:
        self.load(kind_code, [entity_id])
        return self._known[kind_code][entity_id]


def _values_at(holder, hops: Sequence[str]) -> list:
    """The objects a serializer field renders for `holder`: each row of a related manager."""
    # Read as DRF reads a field's source: a mapping by key, a missing related row as None,
    # which ends the path (a node without a file access list has no rows).
    value = holder
    for hop in hops:
        value = get_attribute(value, [hop])
        if value is None:
            return []
    if isinstance(value, BaseManager):
        return list(value.all())
    return list(value) if isinstance(value, (list, tuple)) else [value]


def _rendered_objects(serializer) -> list | None:
    """Every object `serializer` renders in the response it belongs to; None when unknown.

    Followed through the sources of the serializers above it, so a related manager the
    view prefetched is read from the prefetch.
    """
    parent = serializer.parent
    if parent is None:
        return None if serializer.instance is None else [serializer.instance]
    if isinstance(parent, serializers.ListSerializer):
        if parent.parent is None:
            return None if parent.instance is None else list(parent.instance)
        holders, hops = _rendered_objects(parent.parent), parent.source_attrs
    else:
        holders, hops = _rendered_objects(parent), serializer.source_attrs
    if holders is None:
        return None
    return [row for holder in holders for row in _values_at(holder, hops)]


def _renders_for_a_person(context) -> bool:
    """Whether a caller will read this render: not without a request, nor a change-detection state."""
    return context.get("request") is not None and not context.get(RENDER_FOR_NO_PERSON_CONTEXT_KEY)


def _shown_id(
    holder,
    kind: EntityPermissionKind,
    entity_id: int | None,
    rendered_ids: Callable[[], Iterable[int]],
) -> int | None:
    """`entity_id` as the reader of this render may see it: None for an item they cannot View.

    `holder` is the field or serializer rendering the id, and keeps the answers: the
    first id it renders is judged in one query together with `rendered_ids()`, the ids
    it renders for every other object of the response, so a list asks once. An item in
    the recycle bin is judged as if restored, so an edit can send its id back. A render
    no person reads (no request, change detection, internal lookups) shows every id.
    """
    if entity_id is None or not _renders_for_a_person(holder.context):
        return entity_id
    viewability = holder.__dict__.setdefault("_viewability_of_shown_ids", {})
    if entity_id not in viewability:
        wanted = ({entity_id} | set(rendered_ids())) - viewability.keys()
        viewable = EntityPermissionResolver.for_request(holder.context["request"])._viewable_ids(
            kind, wanted, include_binned=True
        )
        viewability.update({wanted_id: wanted_id in viewable for wanted_id in wanted})
    return entity_id if viewability[entity_id] else None


@extend_schema_field(
    {
        "type": "object",
        "description": (
            "Names of the items this object references, by field: a name or null for a "
            "single reference, names by id for a many reference."
        ),
        "additionalProperties": {
            "oneOf": [
                {"type": "string", "nullable": True},
                {"type": "object", "additionalProperties": {"type": "string"}},
            ]
        },
    }
)
class _ReferenceNamesField(serializers.Field):
    """The names of what the rendered object references; left out when no caller reads them."""

    def __init__(self):
        super().__init__(read_only=True)

    def get_attribute(self, instance):
        if not _renders_for_a_person(self.context):
            raise SkipField()
        return instance

    def to_representation(self, instance):
        return self.parent._reference_names_of(instance)


class ReferenceNamesSerializerMixin:
    """Add read-only `reference_names`: the names of the items the object references.

    A name is shown whether or not the caller may view the item; nothing else about an
    item the caller cannot view is. A single reference gives the item's name, or None
    without a reference: `{"agent_definition": "HR salary agent"}`. A many reference
    gives the names by id: `{"tool_ids": {"5": "Web search"}}`. An id that names no live
    item of the organization has no name.

    The names of every object rendered next to this one (the rows of the same list,
    across the lists above it) are read together: one query per kind for the request.
    Rendered without a request, or for a payload no person reads (`RENDER_FOR_NO_PERSON_CONTEXT_KEY`:
    change-detection state, internal lookups), the field is left out.

    Attributes:
        reference_name_fields: Serializer field name → code of the kind it references.
    """

    reference_name_fields: Mapping[str, str] = MappingProxyType({})
    # Reference paths below the object, read with its own so a nested serializer the
    # object renders separately (an inline surface) finds its names already read:
    # source path → kind code.
    _preloaded_reference_paths: Mapping[tuple[str, ...], str] = MappingProxyType({})

    def get_fields(self):
        fields = super().get_fields()
        fields["reference_names"] = _ReferenceNamesField()
        return fields

    def _renders_for_a_person(self) -> bool:
        return _renders_for_a_person(self.context)

    def _referenced_item(self, instance, field_name: str) -> _Reference | None:
        """The item a single reference field points at; None without a request or an item."""
        entity_ids = self._ids_in(instance, field_name)
        if self.context.get("request") is None or not entity_ids:
            return None
        self._load_references(instance)
        [entity_id] = entity_ids
        return _RequestReferences.of(self.context["request"]).get(
            self.reference_name_fields[field_name], entity_id
        )

    def _reference_names_of(self, instance) -> dict:
        self._load_references(instance)
        references = _RequestReferences.of(self.context["request"])
        names = {}
        for field_name, kind_code in self.reference_name_fields.items():
            items = {
                entity_id: references.get(kind_code, entity_id)
                for entity_id in sorted(self._ids_in(instance, field_name))
            }
            if isinstance(self.fields[field_name], ManyRelatedField):
                names[field_name] = {
                    str(entity_id): item.name for entity_id, item in items.items() if item
                }
            else:
                item = next(iter(items.values()), None)
                names[field_name] = item.name if item else None
        return names

    def _load_references(self, instance) -> None:
        """Read the referenced items of every object rendered next to `instance`, once."""
        if getattr(self, "_references_loaded", False):
            return
        self._references_loaded = True
        objects = _rendered_objects(self) or []
        if instance not in objects:
            objects = [*objects, instance]
        ids_by_kind: dict[str, set[int]] = {}
        for field_name, kind_code in self.reference_name_fields.items():
            for rendered in objects:
                ids_by_kind.setdefault(kind_code, set()).update(self._ids_in(rendered, field_name))
        for hops, kind_code in self._preloaded_reference_paths.items():
            for rendered in objects:
                ids_by_kind.setdefault(kind_code, set()).update(_persisted_ids(rendered, hops))
        references = _RequestReferences.of(self.context["request"])
        for kind_code, entity_ids in ids_by_kind.items():
            references.load(kind_code, entity_ids)

    def _ids_in(self, instance, field_name: str) -> frozenset:
        return _persisted_ids(instance, self.fields[field_name].source_attrs)
