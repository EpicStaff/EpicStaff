from collections.abc import Iterator
from contextlib import contextmanager

from django.db import transaction
from django.db.models import F
from rest_framework.exceptions import NotFound
from tables.exceptions import ContentHashConflictError
from tables.graph_collab.notifications import GraphEditNotifier
from tables.models.base_models import BaseGraphEntity
from tables.models.graph_models import AgentNodeTask, Graph
from tables.services.checked_save_locks import lock_org_checked_saves


class GraphContentWriteService:
    """Versions a write of one node, edge, note or agent task like a save of its whole flow."""

    @contextmanager
    def write(
        self,
        user,
        *,
        instance: BaseGraphEntity | AgentNodeTask | None = None,
        target_graph: Graph | None = None,
    ) -> Iterator[None]:
        """Run the enclosed write in one transaction that raises the flow's `save_version`.

        Every flow the write touches (the row's current one and, when it is created in or
        moved to another, that one) is raised by one, and its open editors are told once
        the transaction commits. An exception from the enclosed write undoes all of it.

        `instance` is reloaded once the flows are locked, so the write applies to the row
        as the last save left it, not to the copy the request loaded before waiting.

        Args:
            user: The request's principal, named to the open editors.
            instance: The stored row being changed or deleted; None on a create. Already
                resolved within the caller's organization.
            target_graph: The flow the write puts the row in, or None when it does not say.
                Already checked to be in the caller's organization.

        Raises:
            NotFound: The row or a flow was deleted meanwhile.
            OrgSaveInProgressError: Another checked save of the organization held its lock
                past the wait limit (409).
            ContentHashConflictError: The row was moved to a third flow meanwhile.
        """
        graph_ids = set()
        if instance is not None:
            graph_ids.add(instance.graph_id)
        if target_graph is not None:
            graph_ids.add(target_graph.pk)

        with transaction.atomic():
            # The organization's checked-save lock before any row lock: the checks of the
            # enclosed write may take it, and every checked save takes it first.
            lock_org_checked_saves(
                Graph.all_objects.filter(pk__in=graph_ids).values_list("org_id", flat=True).first()
            )
            # Flow rows first, the written row second: the order in which a bulk save and
            # the schedule trigger take them too, so none of these can deadlock another
            # over them. Deleting something a node points at (soft_delete's `_set_null`)
            # saves the node first and its flow second, so it still can.
            new_save_versions = self._raise_save_versions(graph_ids)
            if instance is not None:
                self._reload(instance, graph_ids)
            # Queued before the write, so editors hear of it before the write's own
            # after-commit work, which can be slow (a Telegram registration).
            for graph_id, new_save_version in new_save_versions.items():
                GraphEditNotifier.notify_graph_saved_after_commit(
                    graph_id=graph_id, new_save_version=new_save_version, user=user
                )
            yield

    @staticmethod
    def _raise_save_versions(graph_ids: set[int]) -> dict[int, int]:
        """Lock the flows in primary key order and return each one's new save_version."""
        # no_key, the lock an UPDATE takes: a run started meanwhile inserts rows that
        # reference the flow, and need not wait for this write.
        locked_save_versions = dict(
            Graph.objects.select_for_update(no_key=True)
            .filter(pk__in=graph_ids)
            .order_by("pk")
            .values_list("pk", "save_version")
        )
        if len(locked_save_versions) != len(graph_ids):
            raise NotFound()
        Graph.objects.filter(pk__in=graph_ids).update(save_version=F("save_version") + 1)
        return {
            graph_id: save_version + 1 for graph_id, save_version in locked_save_versions.items()
        }

    @staticmethod
    def _reload(instance: BaseGraphEntity | AgentNodeTask, locked_graph_ids: set[int]) -> None:
        try:
            instance.refresh_from_db()
        except type(instance).DoesNotExist as error:
            raise NotFound() from error
        # Locking the third flow now could deadlock, being out of primary key order.
        if instance.graph_id not in locked_graph_ids:
            raise ContentHashConflictError()
