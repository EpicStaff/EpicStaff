"""Keeps a role's computed mask in step when own rules go with their item, not through the editor."""

from django.db import transaction
from utils.logger import logger

from rbac.models import Role


class _RolesToRecompute:
    """The roles a transaction deleted own rules of; each is recomputed once, on commit.

    A purged item takes its rules with it (CASCADE), and the computed mask
    (`RolePermission.allowed_permissions`) would keep their actions until the role is
    saved again: the resource-type gate would then still pass an action held only
    through the purged item. A role deleted in the same transaction is skipped.
    """

    def __init__(self, using: str):
        self._using = using
        self.role_ids: set[int] = set()

    def __call__(self) -> None:
        # Imported here: the editor imports the kinds, which the app registry loads first.
        from rbac.access.entity_permissions.editor import RolePermissionEditor

        editor = RolePermissionEditor()
        try:
            for role in Role.objects.using(self._using).filter(pk__in=self.role_ids):
                editor.recompute_allowed(role)
        except Exception:
            # Runs after the commit, before the transaction's other callbacks (trash
            # cleanup, purge logs): a failure here must not cost them. A mask left wide
            # only opens the resource-type gate, every item is still checked on its own,
            # and the next save of the role recomputes it.
            logger.exception(
                "Recomputing the computed mask of roles {} after their rules were deleted failed",
                sorted(self.role_ids),
            )


def _recompute_after_rule_deleted(sender, instance, using, **kwargs) -> None:
    """`post_delete` of every own-rule model: queue the rule's role for a recompute on commit."""
    connection = transaction.get_connection(using)
    # NOTE: `run_on_commit` holds (savepoint ids, callback, robust) per callback waiting
    # for the commit; a callback of a rolled-back savepoint is gone from it, so a later
    # delete queues a new one instead of joining a callback that never runs.
    pending = next(
        (
            callback
            for _savepoint_ids, callback, _robust in connection.run_on_commit
            if isinstance(callback, _RolesToRecompute)
        ),
        None,
    )
    if pending is None:
        pending = _RolesToRecompute(using)
        pending.role_ids.add(instance.role_id)
        transaction.on_commit(pending, using=using)
        return
    pending.role_ids.add(instance.role_id)
