from django.db.models import Q, QuerySet
from rbac.access.entity_permissions.registry import kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.scoping.fields import OrgScopedPrimaryKeyRelatedField
from rest_framework import serializers
from tables.models.base_models import SOFT_DELETE_FIELD_NAMES, without_internal_rows
from tables.serializers.utils.persisted_links import current_linked_ids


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
    """

    def __init__(self, *args, queryset=None, **kwargs):
        if queryset is not None:
            queryset = without_internal_rows(queryset.model.all_objects.all())
        super().__init__(*args, queryset=queryset, **kwargs)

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
