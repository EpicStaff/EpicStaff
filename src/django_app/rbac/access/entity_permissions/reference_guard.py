"""References one item starts to hold to others, checked where no serializer field sees them."""

from collections.abc import Iterable, Mapping
from types import MappingProxyType

from rbac.access.entity_permissions.errors import (
    DeniedEntity,
    EntityPermissionDeniedError,
    _CopyReferenceDeniedError,
    _denied_entities,
)
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION, EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission


class EntityReferenceGuard:
    """Requires what `EntityPermissionRelatedField` requires, for writes that set references by id.

    Starting to reference an item needs View on it and its kind's `reference_action`
    (a subflow: Run; a secret: Use). A reference the item already holds needs nothing,
    so a write that keeps it keeps working after access to the target was lost.

    For writes whose ids do not come from the caller: an import reusing an item it found,
    a version restore. Refused items are named, the ones the caller cannot view too, as
    the referrer shows their names anyway (references show names); like every refusal,
    up to `NAMED_DENIED_LIMIT` of them. Where the caller
    types the ids, use `EntityPermissionRelatedField`, which answers a hidden item like a
    missing one.
    """

    def __init__(self, resolver: EntityPermissionResolver):
        self._resolver = resolver

    def assert_may_reference(
        self,
        references: Mapping[str, Iterable[int]],
        *,
        already_referenced: Mapping[str, Iterable[int]] = MappingProxyType({}),
    ) -> None:
        """Require the reference actions on every newly referenced item, all or nothing.

        One query per kind that has a new reference. An item in the recycle bin is asked
        like any other. An id that names no item of the organization is left to the
        write, which cannot link to it.

        Args:
            references: Ids the write will reference, by kind code.
            already_referenced: Ids the item references now, by kind code.

        Raises:
            EntityPermissionDeniedError: Some newly referenced items lack an action;
                names up to `NAMED_DENIED_LIMIT` of them and counts the rest.
        """
        denied = self._denied(references, already_referenced)
        if denied:
            raise EntityPermissionDeniedError(denied=denied)

    def _assert_may_copy(
        self, copied_kind_code: str, references: Mapping[str, Iterable[int]]
    ) -> None:
        """Require what `assert_may_reference` does of every reference a copy re-creates.

        A copy is a new item: it holds no reference yet, so every one is new.

        Args:
            copied_kind_code: Code of the kind of item being copied, for the message.
            references: Ids the source references, by kind code.

        Raises:
            EntityPermissionDeniedError: Names up to `NAMED_DENIED_LIMIT` items the copy
                may not reference and counts the rest, in the words of a refused copy.
        """
        denied = self._denied(references, MappingProxyType({}))
        if denied:
            raise _CopyReferenceDeniedError(copied_kind_code=copied_kind_code, denied=denied)

    # NOTE: private until its public name is approved; the tool list uses it.
    def _ids_a_copy_may_not_reference(self, kind_code: str, entity_ids: Iterable[int]) -> set[int]:
        """Return the ids among `entity_ids` that `_assert_may_copy` would refuse, in one query.

        For a list that tells ahead of any copy which of its items a copy is refused for;
        no ids, no query.
        """
        kind = kind_for(kind_code)
        return {entity_id for entity_id, _, _ in self._refused(kind, set(entity_ids) - {None})}

    def _denied(
        self,
        references: Mapping[str, Iterable[int]],
        already_referenced: Mapping[str, Iterable[int]],
    ) -> list[DeniedEntity]:
        denied = []
        for kind_code, entity_ids in references.items():
            kind = kind_for(kind_code)
            new_ids = set(entity_ids) - set(already_referenced.get(kind_code, ())) - {None}
            denied.extend(
                entry
                for entity_id, name, missing in self._refused(kind, new_ids)
                for entry in _denied_entities(kind, entity_id, name, missing)
            )
        return denied

    def _refused(self, kind: EntityPermissionKind, new_ids: set[int]) -> list[tuple[int, str, int]]:
        """Return `(id, name, missing actions)` of each item among `new_ids` a reference to it is refused for."""
        if not new_ids:
            return []
        needed = int(Permission.READ | kind.reference_action)
        # Items in the recycle bin too: a reference to one stays until it is purged,
        # and works again once it is restored. `with_actions` still narrows them to
        # the organization's and leaves out the rows the model keeps internal (a
        # system secret), so such a row is never named.
        rows = (
            self._resolver.with_actions(kind, kind.model._base_manager.all())
            .filter(pk__in=new_ids)
            .order_by("pk")
            .values_list("pk", kind.name_field, _MASK_ANNOTATION)
        )
        return [
            (entity_id, name, needed & ~mask)
            for entity_id, name, mask in rows
            if mask & needed != needed
        ]
