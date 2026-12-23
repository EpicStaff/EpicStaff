"""Sessions crew does not hold because they wait for approval: stopping them, and the guard
that asks before a flow change breaks them.

A waiting session has no crew worker, so stopping it is local: Django ends the row,
cancels its open request and drops its checkpoint. Any flow change gives nodes new
runtime names the checkpoint cannot match, hence the guard.
"""

from collections.abc import Iterable

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from tables.exceptions import WaitingSessionsExistError
from tables.models import ApprovalRequest, Session, SessionCheckpoint
from tables.services.approvals.approval_events import ApprovalEvent, ApprovalEventPublisher
from tables.services.redis_service import RedisService

STOPPED_WHILE_WAITING_REASON = "Stopped while waiting for approval"
STOPPED_WHILE_RESUMING_REASON = "Stopped while resuming after approval"
FLOW_CHANGED_REASON = "Flow changed while waiting for approval"


class PausedSessionStopper:
    """Stops sessions without asking crew, which does not hold them."""

    def stop(
        self,
        session_ids: Iterable[int],
        *,
        reason: str,
        from_status: Session.SessionStatus = Session.SessionStatus.WAIT_FOR_USER,
    ) -> list[int]:
        """Stop the sessions still in `from_status`; return the ids it stopped.

        Locks the sessions, so a decision on one of them either finished before (the
        session left `from_status` and is skipped) or waits and then finds its request
        cancelled. Publishes the `stop` status, and the `closed` approval event of each
        cancelled request, after the commit.

        Args:
            reason: Stored in `status_data.reason`.
            from_status: `pending` for a resumed session crew never received.
        """
        with transaction.atomic():
            stopped_ids = list(
                Session.objects.select_for_update(no_key=True, of=("self",))
                .filter(pk__in=list(session_ids), status=from_status)
                .order_by("pk")
                .values_list("pk", flat=True)
            )
            if not stopped_ids:
                return []
            now = timezone.now()
            status_data = {"reason": reason}
            Session.objects.filter(pk__in=stopped_ids).update(
                status=Session.SessionStatus.STOP,
                status_data=status_data,
                status_updated_at=now,
                finished_at=now,
            )
            cancelled_request_ids = list(
                ApprovalRequest.objects.filter(
                    session_id__in=stopped_ids, status=ApprovalRequest.Status.PENDING
                ).values_list("pk", flat=True)
            )
            SessionCheckpoint.objects.filter(session_id__in=stopped_ids).delete()
            transaction.on_commit(
                lambda: self._publish_stops(stopped_ids, status_data), robust=True
            )
            if cancelled_request_ids:
                ApprovalRequest.objects.filter(
                    pk__in=cancelled_request_ids, status=ApprovalRequest.Status.PENDING
                ).update(status=ApprovalRequest.Status.CANCELLED, decided_at=now)
                transaction.on_commit(
                    lambda: ApprovalEventPublisher().publish(
                        cancelled_request_ids, ApprovalEvent.CLOSED
                    ),
                    robust=True,
                )
        return stopped_ids

    def stop_resuming(self, session_id: int) -> bool:
        """Stop a `pending` session whose decided request is on its way back to crew.

        Without this the resume-retry sweep would send it to crew again after the stop.
        Crew may already hold it, so the caller still sends crew the stop.

        Returns:
            True when stopped; False when the session is no resume (a first start, with
            no decided request) or left `pending` meanwhile.
        """
        is_resuming = ApprovalRequest.objects.filter(
            session_id=session_id, status__in=ApprovalRequest.RESUMABLE_STATUSES
        ).exists()
        return is_resuming and bool(
            self.stop(
                [session_id],
                reason=STOPPED_WHILE_RESUMING_REASON,
                from_status=Session.SessionStatus.PENDING,
            )
        )

    @staticmethod
    def _publish_stops(session_ids: list[int], status_data: dict) -> None:
        redis_service = RedisService()
        for session_id in session_ids:
            redis_service.publish_session_status(
                session_id, Session.SessionStatus.STOP, status_data
            )


def count_waiting_sessions(graph_ids: Iterable[int]) -> dict[int, int]:
    """Return `{graph_id: number of its sessions waiting for approval}`; 0 for none."""
    graph_ids = list(graph_ids)
    counts = dict.fromkeys(graph_ids, 0)
    if graph_ids:
        counts.update(
            Session.objects.filter(
                graph_id__in=graph_ids, status=Session.SessionStatus.WAIT_FOR_USER
            )
            .order_by()
            .values("graph_id")
            .annotate(count=Count("pk"))
            .values_list("graph_id", "count")
        )
    return counts


class WaitingSessionsGuard:
    """Refuses a flow change while sessions of the flow wait, unless the caller agreed to stop them."""

    def enforce(self, graph_ids: Iterable[int], *, stop_waiting_sessions: bool) -> None:
        """Call inside the transaction that changes the flows, after the change is validated.

        Raises:
            WaitingSessionsExistError: Sessions wait and `stop_waiting_sessions` is false.
        """
        waiting_ids = list(
            Session.objects.filter(
                graph_id__in=list(graph_ids), status=Session.SessionStatus.WAIT_FOR_USER
            ).values_list("pk", flat=True)
        )
        if not waiting_ids:
            return
        if not stop_waiting_sessions:
            raise WaitingSessionsExistError(count=len(waiting_ids))
        PausedSessionStopper().stop(waiting_ids, reason=FLOW_CHANGED_REASON)
