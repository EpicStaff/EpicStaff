from django.db import models
from rbac.access.entity_permissions.registry import kind_for
from rbac.models.enums import Permission
from rest_framework.exceptions import NotFound
from tables.models import GraphVersion
from tables.services.delete_services.base_delete_service import BaseDeleteService
from tables.services.delete_services.usage import UsageReport, build_reports


class GraphVersionDeleteService(BaseDeleteService):
    """Delete service for GraphVersion entities.

    Nothing in the schema holds an FK to a GraphVersion: Graph has no
    current-version pointer, and restore / create-graph read a version's
    snapshot at call time without keeping a reference back to it. So there is
    no usage to report and nothing can block the delete.

    It still stays inside the family rather than opting out of it: it implements
    `collect_usage` like every sibling and returns one empty report per id, so the
    response carries `skipped: []` and `usage: {...}` like everyone else's and a
    client needs no per-entity branch. The day something starts referencing a
    version, this is where its source goes.

    GraphVersion is a soft-delete root, so `BaseDeleteService._delete_rows`
    removes its rows one at a time.

    A version takes no per-item rules of its own: it follows its flow. A version of
    a flow the caller cannot view is not found, and removing a version edits its
    flow, so every found version needs Edit on its flow, all or nothing.
    """

    model = GraphVersion

    def get_deletable_queryset(self) -> models.QuerySet:
        """Versions of this org's graphs the caller may view. GraphVersion has no org column."""
        viewable_flows = self._entity_permissions.accessible(kind_for("flow"))
        return self.model.objects.filter(
            graph__org_id=self.org_id, graph__in=viewable_flows.values("pk")
        )

    def collect_usage(self, ids: list[int]) -> dict[int, UsageReport]:
        """One empty report per id -- see the class docstring."""
        return build_reports(ids, [])

    def _assert_may_delete(self, found_ids: list[int]) -> None:
        if not found_ids:
            return
        flow_ids = set(
            self.model.objects.filter(pk__in=found_ids).values_list("graph_id", flat=True)
        )
        self._entity_permissions.assert_can(
            kind_for("flow"), flow_ids, Permission.UPDATE, not_found=NotFound()
        )
