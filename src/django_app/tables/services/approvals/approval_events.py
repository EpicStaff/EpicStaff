"""Live updates for the Approvals page: each approver hears when a request opens or closes."""

import json
from collections.abc import Iterable
from enum import StrEnum

from tables.models import ApprovalRecipient
from tables.services.approvals.approver_directory import member_display_name
from tables.services.redis_service import RedisService


class ApprovalEvent(StrEnum):
    OPENED = "opened"
    CLOSED = "closed"


def approval_requests_channel(org_id: int, user_id: int) -> str:
    """Name of the Redis pub/sub channel carrying one approver's request events in one org."""
    return f"approval_requests:org:{org_id}:user:{user_id}"


class ApprovalEventPublisher:
    """Tells the listed approvers of approval requests that the requests opened or closed."""

    def publish(self, request_ids: Iterable[int], event: ApprovalEvent) -> None:
        """Publish `event` for each request to each of its approvers, read as committed now.

        Schedule it with `transaction.on_commit(..., robust=True)`: it reads the request's
        current status and decider, so it must run after the change is stored. One message
        per recipient that still has an account, on `approval_requests_channel`, with
        `{request_id, event, status, decided_by_display}`; `decided_by_display` is null
        unless a member decided.
        """
        request_ids = list(request_ids)
        if not request_ids:
            return
        recipients = (
            ApprovalRecipient.objects.filter(
                request_id__in=request_ids,
                user__isnull=False,
                session__graph__isnull=False,
            )
            .select_related("session__graph", "request__decided_by_user")
            .only(
                "user_id",
                "session",
                "request",
                "session__graph__org_id",
                "request__status",
                "request__decided_by_user__display_name",
                "request__decided_by_user__email",
            )
            .order_by("request_id", "user_id")
        )
        redis_client = RedisService().redis_client
        for recipient in recipients:
            request = recipient.request
            decider = request.decided_by_user
            redis_client.publish(
                approval_requests_channel(recipient.session.graph.org_id, recipient.user_id),
                json.dumps(
                    {
                        "request_id": request.pk,
                        "event": event.value,
                        "status": request.status,
                        "decided_by_display": (
                            member_display_name(decider) if decider is not None else None
                        ),
                    }
                ),
            )
