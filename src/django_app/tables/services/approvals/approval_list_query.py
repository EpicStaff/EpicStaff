from collections.abc import Iterable

from django.db.models import Count, Q
from tables.models import ApprovalRequest
from tables.models.approval_models import ApprovalRequestQuerySet


class ApprovalListQuery:
    """The Approvals list under one set of filters: its rows, tab counts and flow counts.

    Every query narrows `listed`, the requests the caller may list, so nothing here can
    show a row the caller could not list without filters.
    """

    PENDING = "pending"
    DECIDED = "decided"
    OLDEST = "oldest"
    NEWEST = "newest"

    def __init__(
        self,
        listed: ApprovalRequestQuerySet,
        *,
        status: str,
        search: str = "",
        response_type: str | None = None,
        decided_status: str | None = None,
        order: str | None = None,
    ):
        self._listed = listed
        self._pending = status == self.PENDING
        self._search = search
        self._response_type = response_type
        self._decided_status = decided_status
        self._order = order or (self.OLDEST if self._pending else self.NEWEST)

    def rows(self) -> ApprovalRequestQuerySet:
        """Requests matching every filter, with `with_flow()` annotations, in list order.

        Pending requests sort by `created_at`, decided ones by `decided_at` then
        `created_at`; `pk` breaks ties, all in the chosen direction.
        """
        fields = ["created_at", "pk"] if self._pending else ["decided_at", "created_at", "pk"]
        prefix = "-" if self._order == self.NEWEST else ""
        return self._matching().with_flow().order_by(*(prefix + field for field in fields))

    def tab_counts(self) -> dict[str, int]:
        """Pending and decided totals under `search` and `response_type`, in one query.

        The tab and `decided_status` are left out: each tab shows its own total.
        """
        pending = Q(status=ApprovalRequest.Status.PENDING)
        return self._searched().aggregate(
            pending=Count("pk", filter=pending), decided=Count("pk", filter=~pending)
        )

    def flow_counts(self, flow_ids: Iterable[int]) -> dict[str, int]:
        """Rows matching every filter per flow in `flow_ids`, keyed by the flow id as text.

        One grouped query; none when `flow_ids` is empty.
        """
        flow_ids = set(flow_ids)
        if not flow_ids:
            return {}
        grouped = (
            self._matching()
            .filter(session__graph_id__in=flow_ids)
            .values("session__graph_id")
            .annotate(total=Count("pk"))
            .order_by()
        )
        return {str(row["session__graph_id"]): row["total"] for row in grouped}

    def _searched(self) -> ApprovalRequestQuerySet:
        requests = self._listed.searching(self._search)
        if self._response_type:
            requests = requests.filter(response_type=self._response_type)
        return requests

    def _matching(self) -> ApprovalRequestQuerySet:
        requests = self._searched()
        if self._pending:
            return requests.filter(status=ApprovalRequest.Status.PENDING)
        if self._decided_status:
            return requests.filter(status=self._decided_status)
        return requests.exclude(status=ApprovalRequest.Status.PENDING)
