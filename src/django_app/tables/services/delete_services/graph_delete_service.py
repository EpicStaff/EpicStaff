from collections.abc import Iterable
from dataclasses import replace

from rbac.models.enums import ResourceType
from tables.models import Graph, SubGraphNode
from tables.services.approvals.waiting_sessions import (
    WaitingSessionsGuard,
    count_waiting_sessions,
)
from tables.services.delete_services.base_delete_service import BaseDeleteService
from tables.services.delete_services.usage import (
    BucketCollector,
    UsageReport,
    build_reports,
)


class GraphDeleteService(BaseDeleteService):
    """Delete service for Graph (Flow) entities.

    A graph is referenced from exactly one place in the schema --
    `SubGraphNode.subgraph`, i.e. another flow embedding it as a subgraph -- so
    it reports a single FLOWS bucket. The bucket list still exists because the
    shape is shared with entities that genuinely have several.

    Graph is a soft-delete root, so `BaseDeleteService._delete_rows` removes its
    rows one at a time; a queryset delete would bypass `SoftDeleteMixin.delete`
    and destroy them outright.
    """

    model = Graph

    def __init__(self, *, stop_waiting_sessions: bool = False, **kwargs) -> None:
        """Bind the service to one caller, as `BaseDeleteService` does.

        Args:
            stop_waiting_sessions: The caller agreed that binning a flow stops its
                sessions waiting for approval; without it the delete is refused while
                any waits.
        """
        super().__init__(**kwargs)
        self.stop_waiting_sessions = stop_waiting_sessions

    def collect_usage(self, ids: list[int]) -> dict[int, UsageReport]:
        """Which flows embed each graph, and how many of its sessions wait for approval.

        A flow the caller cannot view is named only, and blocks. Waiting sessions are not a
        reference: they never block the delete.
        """
        flows = BucketCollector.for_resource(ResourceType.FLOWS, self._entity_permissions)
        flows.add_rows(self._embedding_flow_rows(ids, self.org_id))
        reports = build_reports(ids, [flows])
        return {
            graph_id: replace(reports[graph_id], waiting_sessions=count)
            for graph_id, count in count_waiting_sessions(ids).items()
        }

    def before_delete(self, ids: list[int]) -> None:
        WaitingSessionsGuard().enforce(ids, stop_waiting_sessions=self.stop_waiting_sessions)

    @staticmethod
    def _embedding_flow_rows(ids: list[int], org_id: int) -> Iterable[tuple[int, int, str | None]]:
        """`(graph_id, parent_flow_id, parent_flow_name)` per embedding node.

        One parent flow embedding the same subgraph through two SubGraphNodes
        yields two rows; the collector folds them into one reference.
        """
        if not ids:
            return []
        return SubGraphNode.objects.filter(subgraph_id__in=ids, graph__org_id=org_id).values_list(
            "subgraph_id", "graph_id", "graph__name"
        )
