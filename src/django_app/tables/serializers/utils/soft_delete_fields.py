from django.db.models import Model, Q, QuerySet
from rbac.access.entity_permissions.errors import EntityPermissionDeniedError, _denied_entities
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_fields import _persisted_ids
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from rest_framework.relations import MANY_RELATION_KWARGS
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES, without_internal_rows
from tables.serializers.utils.persisted_links import current_linked_ids
from tables.serializers.utils.reference_names import _rendered_objects, _shown_id


class ExcludeSoftDeleteFieldsMixin:
    """Leave the soft-delete state out of a ModelSerializer, whatever its
    `Meta.fields` / `Meta.exclude` say.

    Only DeleteService (and restore) write `active`, `soft_deleted_at` and
    `soft_delete_batch`. Exposed, they let a client or an import file bin a row
    past DeleteService, or break the consistency check (a 500).

    NOTE: DRF (3.16) builds the validator for a conditional unique constraint over
    several fields, such as a name unique per org among live rows
    (`fields=("org", "name"), condition=Q(active=True)`), only when `active` is
    among the serializer's fields. With this mixin it never is, so such a clash
    surfaces as an IntegrityError instead of a 400: add an explicit validator if
    the serializer writes names without deduplicating them first. A conditional
    constraint on one field is unaffected: DRF always gives that field a
    UniqueValidator filtered by the condition, unless the serializer declares the
    field itself or empties its validators.
    """

    def get_field_names(self, declared_fields, info):
        field_names = super().get_field_names(declared_fields, info)
        return [name for name in field_names if name not in SOFT_DELETE_FIELD_NAMES]


class KeptLinkPrimaryKeyRelatedField(OrgScopedPrimaryKeyRelatedField):
    """An org-scoped related field that also accepts the binned rows the instance already links to.

    A row in the recycle bin keeps the links to it until it's purged, so a restore brings
    them back working. Saving the linking row unchanged must keep that link, not fail. A new
    link to a binned row is still "Invalid pk", like a missing one. Whatever manager the
    given queryset comes from, the field starts from the model's `all_objects` and narrows
    it to live rows plus the kept ones, so passing `objects` can't quietly undo that. Any
    other filter on the given queryset is dropped too, but the model's `internal_rows`
    (Secret's system rows) are always left out, kept or not.

    "What the row links to now" comes from `current_linked_ids`, so a nested serializer
    resolves it through its hooks (`parent_attribute`, `get_current_secret_reference`).
    Works as a single FK and as the child of `many=True`.

    A link to an item the caller cannot view is theirs to keep, not to change: the read
    shows it as null. A single field takes null (an echo of that read) as keeping the
    link, and refuses any other value, naming the item without its id. A list
    (`many=True`, `_KeptLinkListField`) keeps every such link whatever it sends: the caller
    adds and removes only the items they may view.
    """

    @classmethod
    def many_init(cls, *args, **kwargs):
        list_kwargs = {"child_relation": cls(*args, **kwargs)}
        list_kwargs.update(
            (key, value) for key, value in kwargs.items() if key in MANY_RELATION_KWARGS
        )
        return _KeptLinkListField(**list_kwargs)

    def __init__(self, *args, queryset=None, **kwargs):
        if queryset is not None:
            queryset = without_internal_rows(queryset.model.all_objects.all())
        super().__init__(*args, queryset=queryset, **kwargs)

    def validate_empty_values(self, data):
        if data is None:
            hidden = self._hidden_current_link()
            if hidden is not None:
                return True, hidden
        return super().validate_empty_values(data)

    def to_internal_value(self, data):
        row = super().to_internal_value(data)
        hidden = self._hidden_current_link()
        if hidden is not None and row.pk != hidden.pk:
            kind = kind_for_model(self.queryset.model)
            name = getattr(hidden, kind.name_field)
            raise EntityPermissionDeniedError(
                denied=_denied_entities(kind, hidden.pk, name, int(Permission.READ))
            )
        return row

    def to_representation(self, value):
        entity_id = super().to_representation(value)
        kind = kind_for_model(self.queryset.model)
        if kind is None:
            return entity_id
        return _shown_id(self, kind, entity_id, self._ids_of_every_rendered_object)

    def _ids_of_every_rendered_object(self) -> frozenset:
        """What this field links to on every object its response renders, as stored now."""
        owner, _ = self._owner()
        source_attrs = (
            self.parent.source_attrs
            if isinstance(self.parent, serializers.ManyRelatedField)
            else self.source_attrs
        )
        return frozenset().union(
            *(_persisted_ids(rendered, source_attrs) for rendered in _rendered_objects(owner) or [])
        )

    def _hidden_current_link(self) -> Model | None:
        """The item this single field links to now, when the caller may not view it; else None.

        The child of `many=True` has none: `_KeptLinkListField` keeps those links itself.
        """
        if isinstance(self.parent, serializers.ManyRelatedField):
            return None
        return next(iter(self._hidden_current_links()), None)

    def _hidden_current_links(self) -> list[Model]:
        """The items this field links to now that the caller may not view, in one query.

        An item in the recycle bin is judged as if restored, as the read judges it. A row
        the model keeps internal is never counted.
        """
        request = self.context.get("request")
        kind = kind_for_model(self.queryset.model) if self.queryset is not None else None
        if request is None or kind is None:
            return []
        owner, source = self._owner()
        linked_ids = current_linked_ids(serializer=owner, source=source) if owner else frozenset()
        if not linked_ids:
            return []
        linked = (
            EntityPermissionResolver.for_request(request)
            .with_actions(kind, self.queryset.model._base_manager.all(), include_binned=True)
            .filter(pk__in=linked_ids)
        )
        return [row for row in linked if not getattr(row, _MASK_ANNOTATION) & Permission.READ]

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.context.get("request") is None:
            # Already empty: org scope cannot be applied without a request.
            return queryset
        owner, source = self._owner()
        kept_ids = (
            current_linked_ids(serializer=owner, source=source)
            if owner is not None
            else frozenset()
        )
        return self._linkable_or_kept(queryset, owner, kept_ids)

    def _linkable_or_kept(self, queryset, owner, kept_ids: frozenset) -> QuerySet:
        """`queryset` narrowed to the live rows a new link may name, and to `kept_ids`.

        Of an item kind, a new link may name the items the caller may view. A hidden
        item is then refused here like a missing one, before any other check of the
        write can answer. One the row already links to in another field of the same
        kind is let through: moving it between fields that send it to the same place
        is no new reference, and only `SecretUseService` knows which fields those are.
        It decides that, and Use, for every write of a secret reference.

        One query per lookup, deciding on the looked-up row's own columns and actions.
        """
        live = Q(active=True)
        kept = Q(pk__in=kept_ids)
        kind = kind_for_model(queryset.model)
        if kind is None:
            return queryset.filter(live | kept)
        resolver = EntityPermissionResolver.for_request(self.context["request"])
        linked_by_the_row = self._linked_by_the_row(owner, queryset.model)
        return resolver.with_actions(kind, queryset).filter(
            (live & resolver._viewable_or_among(linked_by_the_row)) | kept
        )

    @staticmethod
    def _linked_by_the_row(owner, model) -> frozenset:
        """What the row links to now through every kept-link field of `owner` to `model`."""
        if owner is None:
            return frozenset()
        linked = set()
        for field in owner.fields.values():
            relation = (
                field.child_relation if isinstance(field, serializers.ManyRelatedField) else field
            )
            if (
                isinstance(relation, KeptLinkPrimaryKeyRelatedField)
                and relation.queryset.model is model
            ):
                linked |= current_linked_ids(serializer=owner, source=field.source)
        return frozenset(linked)

    def _owner(self):
        """The serializer holding this field, and the field's source on it.

        As the child of a `many=True` field the parent is a ManyRelatedField, so the
        serializer and the source are one level up.
        """
        parent = self.parent
        if isinstance(parent, serializers.ManyRelatedField):
            return parent.parent, parent.source
        return parent, self.source


class _KeptLinkListField(serializers.ManyRelatedField):
    """The `many=True` form of KeptLinkPrimaryKeyRelatedField.

    The linked items the caller cannot view are kept whatever the list says: the read
    shows each as null, so a null in the list stands for one, and leaving one out
    removes nothing. Items the caller may view are added and removed as sent; a new
    item they cannot view is refused by the child like a missing one.
    """

    def to_internal_value(self, data):
        hidden = self.child_relation._hidden_current_links()
        if hidden and isinstance(data, list):
            data = [item for item in data if item is not None]
        rows = super().to_internal_value(data)
        sent_ids = {row.pk for row in rows}
        return [*rows, *(row for row in hidden if row.pk not in sent_ids)]
