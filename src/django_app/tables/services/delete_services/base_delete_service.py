from abc import ABC, abstractmethod
from collections.abc import Iterable
from functools import cached_property

from django.db import models, transaction
from django.db.models.deletion import ProtectedError, RestrictedError
from rbac.access.effective import EffectivePermissions
from rbac.access.entity_permissions.kinds import EntityPermissionKind
from rbac.access.entity_permissions.registry import kind_for, kind_for_model
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models import LastEditTrackedModel
from rbac.models.enums import Permission
from rbac.scoping.entity_permission_mixins import _item_id_of
from rest_framework.exceptions import NotFound
from src.shared.models import UserAction
from tables.exceptions import InUseRestrictedError
from tables.models.base_models import SoftDeleteMixin
from tables.services.delete_services.usage import (
    BulkDeleteResult,
    SkipEntry,
    SkipReason,
    UsageReport,
)
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from user_audit.recorder import record_user_action


class _ItemDeleteRule:
    """Which requested rows a caller may delete: the one rule of every bulk delete.

    A row of the kind is an item and needs Delete. A row that belongs to an item (a
    version of a flow, a document of a knowledge source) follows it through
    `root_path`, one link from the row to its item: removing the row edits the item, so
    it needs Edit on the item, unless `root_action` says otherwise. A row whose item the
    caller cannot View is left out, like a missing or foreign id, so the endpoint answers
    for it in its own words for "not found". Every row found must pass, all or nothing.

    Args:
        root_path: The row's link to its item, e.g. "graph"; None for rows of the kind.
        root_action: The action removing a row needs on its item: Edit, or Delete for a
            flow's sessions. Read only with `root_path`.
    """

    def __init__(
        self,
        entity_permissions: EntityPermissionResolver,
        kind: EntityPermissionKind,
        *,
        root_path: str | None = None,
        root_action: Permission = Permission.UPDATE,
    ):
        self._entity_permissions = entity_permissions
        self._kind = kind
        self._root_path = root_path
        self._root_action = root_action

    def viewable(self, queryset: models.QuerySet) -> models.QuerySet:
        """Narrow `queryset` to the rows the caller may View, or whose item it may View."""
        if self._root_path is None:
            return self._entity_permissions.accessible(self._kind, queryset=queryset)
        viewable_items = self._entity_permissions.accessible(self._kind).values("pk")
        return queryset.filter(**{f"{self._root_path}__in": viewable_items})

    def assert_may_delete(self, found: Iterable[models.Model]) -> None:
        """Require the delete's action on every found row, all or nothing; no query for none.

        The rows come from `viewable`, so a refusal names only items the caller can see.

        Raises:
            EntityPermissionDeniedError: Some item lacks the action; nothing may be deleted.
        """
        if self._root_path is None:
            item_ids, action = {row.pk for row in found}, Permission.DELETE
        else:
            item_ids = {_item_id_of(row, self._root_path) for row in found}
            action = self._root_action
        if item_ids:
            self._entity_permissions.assert_can(self._kind, item_ids, action, not_found=NotFound())


class BaseDeleteService(ABC):
    """Base class for entity bulk-delete services.

    Owns the whole algorithm -- scope, usage, skip, delete -- so each entity
    declares only two things: which rows its org may delete, and what
    references them.

    Unlike BaseCopyService, which is a thin interface (one abstract method, no
    state), this is a template method: the shared part is the valuable part, so
    it needs `model` and overridable hooks. The style is still copied from
    copy_services -- absolute imports, `...` abstract bodies, one-line summaries.

    A `model` whose rows take per-item rules (a kind in the entity permission
    registry) is checked per item, on every path: a row the caller cannot View is
    not found, like a missing or foreign id, and every row found needs Delete, all
    or nothing. A `model` whose rows belong to such an item declares
    `_followed_item`: a row follows its item, and removing it needs Edit on the item.
    Any other model keeps the resource-type gate of its viewset alone.
    """

    # (kind code, the row's link to its item), for rows that belong to an item.
    _followed_item: tuple[str, str] | None = None

    def __init__(self, *, org_id: int, effective: EffectivePermissions, user) -> None:
        """Bind the service to one caller.

        Args:
            user: The requesting user, recorded as who deleted each row that
                lands in the recycle bin, as a single DELETE does. None records no
                person. Required, so a caller cannot forget it. Rows that are deleted
                for good ignore it.
        """
        self.org_id = org_id
        self.effective = effective
        self.user = user

    @property
    @abstractmethod
    def model(self) -> type[models.Model]:
        """The entity this service deletes.

        Concrete subclasses set it as a plain class attribute; one that forgets
        cannot be instantiated.
        """

    @abstractmethod
    def collect_usage(self, ids: list[int]) -> dict[int, UsageReport]:
        """Per-id report of which visible/hidden resources reference each row.

        Must return an entry for every id passed in -- the response shape is
        uniform across entities and across rows. An entity nothing can reference
        returns empty reports rather than opting out of the contract.
        """

    def get_deletable_queryset(self) -> models.QuerySet:
        """Rows this org is allowed to delete.

        Deletability is not visibility: the default is ownership, and hybrid
        models must narrow rather than widen it. Globally visible rows belong
        to no org and must never be deletable through an org-scoped endpoint.
        """
        return self.model.objects.filter(org_id=self.org_id)

    def assert_deletable(self, instance: models.Model) -> None:
        """Guard for the single-object destroy path. Call it inside a transaction.

        Runs the same rule as bulk, so a caller cannot bypass the block by
        deleting one id at a time. Like bulk, it re-reads the row through the
        deletable scope under a row lock: a row outside the scope is a 404, and
        the lock holds until the caller's delete commits in the same
        transaction.
        """
        found = self._resolve([instance.pk], lock=True)
        if not found:
            raise NotFound()
        self._assert_may_delete(found)
        report = self.collect_usage([instance.pk])[instance.pk]
        if report.blocked:
            raise InUseRestrictedError()
        self.before_delete([instance.pk])

    def before_delete(self, ids: list[int]) -> None:
        """Run inside the delete's transaction, once the rows to delete are known and locked.

        For an entity whose delete must first end or refuse something else; raising
        rolls the whole delete back. Does nothing by default.
        """

    def delete(self, ids: list[int]) -> BulkDeleteResult:
        """Delete every requested id this caller may delete, and report the rest.

        Raises:
            CrossOrgCascadeError: A row's soft delete would reach another
                organization's rows. Not reported per id: it means the data holds a
                link no API path creates, so the whole request rolls back (409).
        """
        ids = list(dict.fromkeys(ids))

        # One transaction around read-decide-write: evaluating usage outside it
        # would let a concurrent request attach the entity to something hidden
        # between the check and the delete. The row lock also covers a *new*
        # referencing row: on PostgreSQL inserting an FK takes FOR KEY SHARE on
        # the target, which waits on this FOR UPDATE and then fails once the
        # row is gone. The gap left is soft delete, where the row survives and
        # the waiting insert goes through.
        with transaction.atomic():
            found = self._resolve(ids, lock=True)
            # Every pk is read up front: Model.delete() clears it on the
            # instance, so anything derived from `found` afterwards would see
            # None. This is the one ordering constraint in the method.
            found_ids = [obj.pk for obj in found]
            self._assert_may_delete(found)
            usage = self.collect_usage(found_ids)
            deletable, skipped = self._partition(found, usage)
            deletable_ids = [obj.pk for obj in deletable]
            self.before_delete(deletable_ids)
            deleted_ids, blocked_at_delete = self._delete_rows(deletable, self.user)

        # Usage was needed above to decide what to skip, but it is the preview
        # payload: on a real delete it adds nothing actionable -- visible
        # entities are gone, blocked ones report visible_count=0. `{}` rather
        # than dropping the key, so the response shape never varies.
        return BulkDeleteResult(
            dry_run=False,
            deletable_ids=deletable_ids,
            deleted_ids=deleted_ids,
            not_found_ids=self._not_found_ids(ids, found_ids),
            skipped=skipped + blocked_at_delete,
            usage={},
        )

    def preview(self, ids: list[int]) -> BulkDeleteResult:
        """What a real call would do. Opens no transaction -- it writes nothing."""
        ids = list(dict.fromkeys(ids))
        found = self._resolve(ids, lock=False)
        found_ids = [obj.pk for obj in found]
        self._assert_may_delete(found)
        usage = self.collect_usage(found_ids)
        deletable, skipped = self._partition(found, usage)

        return BulkDeleteResult(
            dry_run=True,
            deletable_ids=[obj.pk for obj in deletable],
            deleted_ids=[],
            not_found_ids=self._not_found_ids(ids, found_ids),
            skipped=skipped,
            usage=usage,
        )

    def _resolve(self, ids: list[int], *, lock: bool) -> list[models.Model]:
        """The requested rows this org may delete and the caller may View, in request order."""
        queryset = self._viewable(self.get_deletable_queryset()).filter(pk__in=ids)
        if lock:
            # of=("self",) so a queryset that joins to reach its org (e.g.
            # GraphVersion via graph__org_id) locks only the target rows.
            # Locking in pk order means two overlapping bulk deletes wait on
            # each other instead of deadlocking.
            queryset = queryset.order_by("pk").select_for_update(of=("self",))
        by_id = {obj.pk: obj for obj in queryset}
        return [by_id[entity_id] for entity_id in ids if entity_id in by_id]

    @staticmethod
    def _not_found_ids(ids: list[int], found_ids: list[int]) -> list[int]:
        """Ids that do not exist, belong to another org, are not deletable or not viewable.

        All four collapse into one bucket on purpose: telling them apart would
        leak the existence of rows the caller cannot act on. Takes ids rather
        than instances because the instances may already have been deleted.
        """
        resolved = set(found_ids)
        return [entity_id for entity_id in ids if entity_id not in resolved]

    @cached_property
    def _entity_permissions(self) -> EntityPermissionResolver:
        return EntityPermissionResolver(self.effective, self.org_id)

    @cached_property
    def _item_delete_rule(self) -> _ItemDeleteRule | None:
        if self._followed_item is not None:
            kind_code, root_path = self._followed_item
            return _ItemDeleteRule(
                self._entity_permissions, kind_for(kind_code), root_path=root_path
            )
        kind = kind_for_model(self.model)
        return None if kind is None else _ItemDeleteRule(self._entity_permissions, kind)

    def _viewable(self, queryset: models.QuerySet) -> models.QuerySet:
        """Narrow `queryset` to the rows the caller may View, when the model takes per-item rules."""
        if self._item_delete_rule is None:
            return queryset
        return self._item_delete_rule.viewable(queryset)

    def _assert_may_delete(self, found: list[models.Model]) -> None:
        """Require the delete's action on every found row, when it has an item; see `_ItemDeleteRule`."""
        if self._item_delete_rule is not None:
            self._item_delete_rule.assert_may_delete(found)

    def _partition(
        self, found: list[models.Model], usage: dict[int, UsageReport]
    ) -> tuple[list[models.Model], list[SkipEntry]]:
        """Split found rows into those to delete and those to report as skipped."""
        deletable: list[models.Model] = []
        skipped: list[SkipEntry] = []

        for obj in found:
            if usage[obj.pk].blocked:
                skipped.append(SkipEntry(id=obj.pk, reason=SkipReason.IN_USE_RESTRICTED))
            else:
                deletable.append(obj)

        return deletable, skipped

    def _delete_rows(
        self, instances: list[models.Model], deleted_by: object | None
    ) -> tuple[list[int], list[SkipEntry]]:
        """Remove rows that passed every check.

        Soft-delete roots MUST go row by row: SoftDeleteMixin overrides
        delete() on the *instance*, and QuerySet.delete() bypasses that
        override entirely -- a bulk delete would silently hard-delete them.
        Everything else takes the queryset path, where the cascade is collected
        once for the whole set instead of once per row, and each row is recorded as a
        `deleted` user action (the row-by-row path's deletes record themselves).
        """
        if not instances:
            return [], []

        if issubclass(self.model, SoftDeleteMixin):
            return self._delete_one_by_one(instances, deleted_by)

        # Recorded first, while each row still has its primary key; a failed delete rolls
        # the transaction back, and the records with it.
        for obj in instances:
            record_user_action(action=UserAction.DELETED, org_id=self.org_id, target=obj)
        self.model.objects.filter(pk__in=[obj.pk for obj in instances]).delete()
        return [obj.pk for obj in instances], []

    @staticmethod
    def _delete_one_by_one(
        instances: list[models.Model], deleted_by: object | None
    ) -> tuple[list[int], list[SkipEntry]]:
        """Delete each row in its own savepoint, reporting the ones refused.

        Only the row-by-row path gets partial success. The queryset path above
        cannot: a failure there rolls back the batch. That asymmetry is safe
        today because no reverse FK on the queryset-path entities uses PROTECT
        or RESTRICT, so there is nothing for those deletes to be refused by.
        Revisit this the moment a PROTECT lands on any of them.

        A recycle-bin root (last-edit tracked) goes through move_to_recycle_bin,
        the same call a single DELETE makes, so the deleter is recorded.

        ImproperlyConfigured is deliberately NOT caught: it means a broken FK
        declaration, which is a bug to surface, not a row to skip.
        """
        deleted_ids: list[int] = []
        refused: list[SkipEntry] = []

        for obj in instances:
            entity_id = obj.pk  # capture before delete() clears it
            try:
                # Nested inside the caller's atomic block, so this is a
                # savepoint: one refused row does not lose the whole batch.
                with transaction.atomic():
                    if isinstance(obj, LastEditTrackedModel):
                        move_to_recycle_bin(obj, deleted_by)
                    else:
                        obj.delete()
            except (ProtectedError, RestrictedError):
                refused.append(SkipEntry(id=entity_id, reason=SkipReason.PROTECTED))
                continue
            deleted_ids.append(entity_id)

        return deleted_ids, refused
