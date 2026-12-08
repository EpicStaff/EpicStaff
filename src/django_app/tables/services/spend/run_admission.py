"""Work that can spend on LLMs does not start while its organisation's spend limit is reached.

Registered as a run-admission check (`tables.services.run_admission`) in `TablesConfig.ready()`,
so every path that starts such work refuses it before anything is written, and triggers log
the refusal as they log any other. A model called outside a flow (indexing, the flow
assistant, a decision-table explanation) and a voice agent's call are always refused at the
limit. Only flows with an agent or task node, in the flow or in any subflow it runs, are
refused: other nodes that call an LLM are stopped at that call by the ledger's own check.
Work that already started is stopped by the ledger, not here.
"""

from datetime import datetime

from django.utils import timezone
from src.shared.spend import SpendLimitReached, check
from src.shared.spend.errors import SPEND_LIMIT_REACHED_CODE
from tables.models.graph_models import AgentNode, SubGraphNode, TaskNode
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunAdmissionRefusedError, RunKind, RunSubject

# Runs that call a model as soon as they start, whatever they hold: a model config called
# outside a flow and a voice agent's call. No voice channel: the realtime service checks the
# limit itself when a call connects.
_ALWAYS_SPENDING_KINDS = frozenset({RunKind.LLM_CONFIG, RunKind.EMBEDDING_CONFIG, RunKind.REALTIME})


class SpendLimitRefusedError(RunAdmissionRefusedError):
    """The organisation reached a spend limit; the body names the period, the limit and the reset."""

    status_code = 429
    default_code = SPEND_LIMIT_REACHED_CODE
    default_detail = "This organization reached its spend limit."

    def __init__(self, reached: SpendLimitReached):
        self.log_key = f"spend_limit_reached:{reached.period}"
        body = reached.response_body()
        # The envelope adds `code` from `default_code`, after its own `status_code`.
        del body["code"]
        self.extra_response_data = body
        super().__init__(detail=body["detail"])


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
    """Refuses a run that can spend while a spend limit of its organisation is reached.

    The graph walk runs once; the re-check just before the handover reads Redis again only
    for a flow that needed the check.
    """

    def check(self, subject: RunSubject) -> bool:
        needs_check = subject.kind in _ALWAYS_SPENDING_KINDS or (
            subject.kind is RunKind.FLOW and flow_needs_spend_check(subject.subject_id)
        )
        if needs_check:
            _check_spend(subject.organization_id, timezone.now())
        return needs_check

    def recheck(self, subject: RunSubject, first_look: bool) -> None:
        if first_look:
            _check_spend(subject.organization_id, timezone.now())
