"""A flow that can spend on LLMs starts no run while its organisation's spend limit is reached.

Registered as a run-admission check (`tables.services.run_admission`) in `TablesConfig.ready()`,
so every path that starts a flow run refuses it before anything is written, and triggers log
the refusal as they log any other. Indexing (an embedding config run) is always refused at
the limit. Only flows with an agent or task node, in the flow or in any subflow it runs, are
refused: other nodes that call an LLM are stopped at that call by
the ledger's own check. Runs that already started are stopped by the ledger, not here.
"""

from datetime import datetime

from django.utils import timezone
from src.shared.spend import SpendLimitReached, check
from tables.models.graph_models import AgentNode, SubGraphNode, TaskNode
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunAdmissionRefusedError, RunKind, RunSubject

_PERIOD_ADJECTIVES = {"day": "daily", "week": "weekly", "month": "monthly", "year": "yearly"}


class SpendLimitRefusedError(RunAdmissionRefusedError):
    """The organisation reached a spend limit; the body names the period, the limit and the reset."""

    status_code = 429
    default_code = "spend_limit_reached"
    default_detail = "This organization reached its spend limit."

    def __init__(self, reached: SpendLimitReached):
        self.log_key = f"spend_limit_reached:{reached.period}"
        resets = reached.resets_at.strftime("%Y-%m-%d %H:%M")
        detail = (
            f"This organization reached its {_PERIOD_ADJECTIVES[reached.period]} spend limit "
            f"(${reached.limit_usd:.2f}). It resets on {resets} UTC."
        )
        self.extra_response_data = {
            "period": reached.period,
            "limit_usd": f"{reached.limit_usd:.2f}",
            "spent_usd": str(reached.spent_usd),
            "resets_at": reached.resets_at,
            "detail": detail,
        }
        super().__init__(detail=detail)


def flow_needs_spend_check(graph_id: int) -> bool:
    """Tell whether the flow, or a flow its subflow nodes run at any depth, has an agent or task node.

    Nodes in the recycle bin do not count. Each flow is visited once, so flows that run each
    other cannot loop. At most three queries per level of subflow depth.
    """
    visited: set[int] = set()
    frontier = {graph_id}
    while frontier:
        if (
            AgentNode.objects.filter(graph_id__in=frontier).exists()
            or TaskNode.objects.filter(graph_id__in=frontier).exists()
        ):
            return True
        visited |= frontier
        subflow_ids = SubGraphNode.objects.filter(
            graph_id__in=frontier, subgraph_id__isnull=False
        ).values_list("subgraph_id", flat=True)
        frontier = set(subflow_ids) - visited
    return False


def _check_spend(organization_id: int, now: datetime) -> None:
    try:
        check(RedisService().redis_client, org_id=organization_id, now=now)
    except SpendLimitReached as reached:
        raise SpendLimitRefusedError(reached) from reached


class SpendLimitRunCheck:
    """Refuses a flow run that can spend while a spend limit of its organisation is reached.

    The graph walk runs once; the re-check just before the handover reads Redis again only
    for a flow that needed the check.
    """

    def check(self, subject: RunSubject) -> bool:
        # Indexing is the one run of an embedding config outside a flow, and it always spends.
        needs_check = subject.kind is RunKind.EMBEDDING_CONFIG or (
            subject.kind is RunKind.FLOW and flow_needs_spend_check(subject.subject_id)
        )
        if needs_check:
            _check_spend(subject.organization_id, timezone.now())
        return needs_check

    def recheck(self, subject: RunSubject, first_look: bool) -> None:
        if first_look:
            _check_spend(subject.organization_id, timezone.now())
