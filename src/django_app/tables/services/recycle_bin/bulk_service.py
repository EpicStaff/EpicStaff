"""Restore or purge several recycle-bin items at once: selected ones, or a whole bin."""

import time
from collections.abc import Callable

from django.db import transaction
from django.db.models import Model, QuerySet
from rest_framework.exceptions import APIException
from tables.exceptions import NotInRecycleBinError, OrgSaveInProgressError
from tables.services.approvals.approver_change_access import approver_change_access
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.recycle_bin.bin_service import RecycleBinService
from tables.services.recycle_bin.bulk_results import BulkFailure, BulkPurgeResult, BulkRestoreResult
from tables.services.recycle_bin.purge_service import PurgeService
from tables.services.recycle_bin.registry import BinResource
from tables.services.recycle_bin.restore_service import RestoreService
from tables.services.secrets.secret_code_inspector import secret_code_access
from tables.services.trigger_nodes import trigger_node_access
from user_audit.context import mark_request_handled
from utils.logger import logger

_UNEXPECTED_FAILURE = "Something went wrong with this item. Try it again on its own."


class RecycleBinBulkService:
    """Each item is its own transaction, so one failing item doesn't undo or stop the others.

    Each restored or purged item records its own user action; a request that changed no
    item records nothing, its fallback record included.
    """

    @classmethod
    def restore_many(
        cls,
        resource: BinResource,
        org_id: int,
        ids: list[int] | None,
        user,
        *,
        binned: QuerySet,
        _assert_may_restore: Callable[[list], None] | None = None,
    ) -> BulkRestoreResult:
        """Restore `ids` in order, or every item of `binned` when `ids` is None.

        An item `user` may not restore (it brings trigger nodes back without flows:USE,
        Human node approvers back without flows:USE and memberships:READ, or code declaring
        secrets without secrets:USE) is reported as failed with that refusal; the others are
        still restored.

        For a resource with `restore_without_owner` (flow versions), the items go newest
        first and share one set of new owners: the first version of a binned flow that
        comes back (the newest, unless its restore is refused) makes the new flow, and the
        others of that flow move into it.

        Args:
            binned: The org's bin entries `user` may restore: RecycleBinService.binned()
                for `resource`, narrowed to the items the user could View.
            _assert_may_restore: The viewset's own check of one item (its owner's Edit),
                asked of each item in turn; a refusal fails that item alone.

        Raises:
            NotInRecycleBinError: an id isn't in `binned`; nothing is restored.
        """
        mark_request_handled()
        result = BulkRestoreResult()
        new_owners: dict[int, Model] = {}
        newest_first = resource.restore_without_owner is not None
        roots = cls._roots(resource, binned, ids, newest_first=newest_first)
        for root in roots:
            try:
                with transaction.atomic():
                    # The checks judge the item under the lock its restore takes.
                    lock_org_checked_saves(org_id)
                    if _assert_may_restore is not None:
                        _assert_may_restore([root])
                    _assert_user_may_restore(resource, user, org_id, root)
                    restored = RestoreService.restore(root, user=user, new_owners=new_owners)
                result.restored.append(restored)
            except OrgSaveInProgressError as error:
                # Every later item would wait out the same lock: report them all now.
                for left in (root, *roots):
                    result.failed.append(cls._failure(resource, left, error))
                break
            except Exception as error:  # one item mustn't stop the rest; reported per item
                result.failed.append(cls._failure(resource, root, error))
        return result

    @classmethod
    def purge_many(
        cls,
        resource: BinResource,
        org_id: int,
        ids: list[int] | None,
        *,
        actor: str,
        until: float | None = None,
    ) -> BulkPurgeResult:
        """Delete `ids` for good, or every item of the org's bin when `ids` is None.

        `until` is a `time.monotonic()` deadline: past it, the items left are left for a
        later call. It's checked after each item, so a call always does at least one.

        Raises:
            NotInRecycleBinError: an id isn't in this org's bin; nothing is purged.
        """
        mark_request_handled()
        result = BulkPurgeResult()
        for root in cls._roots(resource, RecycleBinService.binned(resource, org_id), ids):
            pk = root.pk
            try:
                PurgeService.purge(root, actor=actor)
                result.purged.append(pk)
            except Exception as error:  # one item mustn't stop the rest; reported per item
                result.failed.append(cls._failure(resource, root, error, pk=pk))
            if until is not None and time.monotonic() >= until:
                break
        return result

    @staticmethod
    def _roots(
        resource: BinResource,
        binned: QuerySet,
        ids: list[int] | None,
        *,
        newest_first: bool = False,
    ):
        """The binned rows to act on, re-read one by one: an earlier item may have taken a later one along.

        `newest_first` orders them by when the rows were created, newest first, instead of
        the order asked for (or, for the whole bin, the most recently deleted first).
        """
        if ids is None:
            ordering = _newest_first(resource) if newest_first else ("-soft_deleted_at", "-pk")
            target_ids = list(binned.order_by(*ordering).values_list("pk", flat=True))
        else:
            target_ids = list(dict.fromkeys(ids))
            if binned.filter(pk__in=target_ids).count() != len(target_ids):
                raise NotInRecycleBinError()
            if newest_first:
                target_ids = list(
                    binned.filter(pk__in=target_ids)
                    .order_by(*_newest_first(resource))
                    .values_list("pk", flat=True)
                )
        for pk in target_ids:
            root = binned.filter(pk=pk).first()
            if root is not None:
                yield root

    @staticmethod
    def _failure(
        resource: BinResource, root, error: Exception, pk: int | None = None
    ) -> BulkFailure:
        if isinstance(error, APIException):
            message = str(error.detail)
        else:
            logger.exception(
                "Recycle bin bulk action failed for {} {}", resource.model.__name__, root.pk
            )
            message = _UNEXPECTED_FAILURE
        return BulkFailure(id=pk or root.pk, name=_failure_name(resource, root), message=message)


def _failure_name(resource: BinResource, root) -> str:
    """The failed item's name; empty when it lives outside this database and can't be read.

    The name only labels the failure: an unreachable sandbox (often the failure itself)
    must not turn one reported failure into a failed request.
    """
    if resource.names_from is None:
        return getattr(root, resource.name_field)
    try:
        return resource.name_of(root) or ""
    except Exception:
        logger.exception("Could not read the name of {} {}", resource.model.__name__, root.pk)
        return ""


def _assert_user_may_restore(resource: BinResource, user, org_id: int, root) -> None:
    """Ask what restoring `root` brings back of the caller: its trigger nodes, its approvers, its secret code, its file access.

    The one chain a single and a bulk restore both run, after the viewset's own check of
    the item. A system restore (`RestoreService.restore` alone) asks none of it.
    """
    trigger_node_access.assert_user_may_restore(user, org_id, root)
    approver_change_access.assert_user_may_restore(user, org_id, root)
    secret_code_access.assert_user_may_restore(user, org_id, root)
    if resource._assert_may_restore_file_access is not None:
        resource._assert_may_restore_file_access(user, org_id, root)


def _newest_first(resource: BinResource) -> tuple[str, ...]:
    """Newest rows first: by `created_at` where the model has one, else by pk."""
    field_names = {model_field.name for model_field in resource.model._meta.concrete_fields}
    return ("-created_at", "-pk") if "created_at" in field_names else ("-pk",)
