from datetime import timedelta

from django.db import transaction
from django.db.models import F, Value
from django.db.models.functions import Extract, Floor, Greatest
from django.utils import timezone
from rest_framework.exceptions import NotFound
from src.shared.models import PauseRequest
from storage_credentials.models import TemporaryStorageAccount
from tables.exceptions import SessionNotRunningError
from tables.models import (
    ApprovalRecipient,
    ApprovalRequest,
    HumanApprovalNode,
    Session,
    SessionCheckpoint,
)
from tables.services.approvals.approval_events import ApprovalEvent, ApprovalEventPublisher
from tables.services.approvals.approver_directory import OrgApproverDirectory
from tables.services.approvals.checkpoint_cipher import CheckpointCipher
from tables.services.redis_service import RedisService
from tables.services.session_callbacks.service import SessionCallbackService
from utils.graph_utils import runtime_node_name

PAUSABLE_STATUSES = (Session.SessionStatus.PENDING, Session.SessionStatus.RUN)


class SessionPauseService:
    """Stores a session crew paused at a Human approval node, so crew can let it go."""

    def __init__(self, cipher: CheckpointCipher | None = None) -> None:
        self._cipher = cipher or CheckpointCipher()

    def pause(self, session_id: int, pause: PauseRequest) -> bool:
        """Store the checkpoint, open the approval request and set the session waiting.

        The request keeps a copy of the node's form, so a later edit of the node does not
        change what it asks. The session's callback receiver, if it has one, gets a "session
        paused" notice, and the session's `time_to_live_used` grows by the seconds it ran
        since its last status change. One transaction for all of it, under the session's row
        lock.
        After the commit the `wait_for_user` status and the request's `opened` approval
        event are published, then the storage accounts the session held before the pause
        are revoked. Accounts issued later belong to a resume that may already be on its
        way to crew, so they are kept.

        A session may still be `pending`: crew can reach the node before its `run` status
        is stored.

        Returns:
            True when stored now; False when this `interrupt_id` was stored before (crew
            retried) and nothing changed.

        Raises:
            NotFound: No such session, or the node is not a Human approval node of its flow.
            SessionNotRunningError: The session is neither `pending` nor `run` (stopped
                meanwhile).
        """
        with transaction.atomic():
            session = (
                Session.objects.select_for_update(no_key=True, of=("self",))
                .select_related("graph")
                .filter(pk=session_id)
                .first()
            )
            if session is None or session.graph is None:
                raise NotFound("The session wasn't found.")
            if ApprovalRequest.objects.filter(
                session=session, interrupt_id=pause.interrupt_id
            ).exists():
                return False
            if session.status not in PAUSABLE_STATUSES:
                raise SessionNotRunningError()
            node = (
                HumanApprovalNode.objects.filter(pk=pause.node_id, graph_id=session.graph_id)
                .prefetch_related("approver_users")
                .first()
            )
            if node is None:
                raise NotFound("The Human approval node wasn't found in the session's flow.")

            # A session pauses again on every visit to a node; the newest checkpoint is the one
            # it resumes from.
            SessionCheckpoint.objects.update_or_create(
                session=session,
                defaults={
                    "encrypted_data": self._cipher.encrypt(pause.checkpoint),
                    "checkpoint_format": pause.checkpoint_format,
                    "langgraph_version": pause.langgraph_version,
                    "crew_envelope": pause.envelope.model_dump(mode="json"),
                    "interrupt_id": pause.interrupt_id,
                },
            )
            now = timezone.now()
            request = ApprovalRequest.objects.create(
                session=session,
                interrupt_id=pause.interrupt_id,
                node=node,
                runtime_node_name=runtime_node_name(
                    node_name=node.node_name, node_number=node.node_number, node_id=node.pk
                ),
                message=pause.message,
                response_type=node.response_type,
                choices=node.choices,
                allow_multiple_choices=node.allow_multiple_choices,
                allow_other_answer=node.allow_other_answer,
                created_at=now,
                expires_at=(
                    now + timedelta(seconds=node.timeout_seconds)
                    if node.timeout_enabled and node.timeout_seconds
                    else None
                ),
            )
            ApprovalRecipient.objects.bulk_create(self._recipients(session, request, node))
            # The running stretch began at the last status change. Its seconds count against
            # the time to live, so a resume gets only what is left. The wait does not count.
            running_seconds = Floor(Extract(Value(now) - F("status_updated_at"), "epoch"))
            Session.objects.filter(pk=session.pk).update(
                status=Session.SessionStatus.WAIT_FOR_USER,
                status_updated_at=now,
                time_to_live_used=F("time_to_live_used") + Greatest(running_seconds, Value(0)),
            )
            SessionCallbackService.notify_paused(
                session.pk, changed_at=now, expires_at=request.expires_at
            )
            account_ids = list(
                TemporaryStorageAccount.objects.filter(session_id=session.pk).values_list(
                    "pk", flat=True
                )
            )
            # Separate callbacks, the status first: the revoke is slow (a storage backend
            # call), and its failure must not keep the status from the streams.
            transaction.on_commit(
                lambda: RedisService().publish_session_status(
                    session.pk, Session.SessionStatus.WAIT_FOR_USER, status_data={}
                ),
                robust=True,
            )
            transaction.on_commit(
                lambda: ApprovalEventPublisher().publish([request.pk], ApprovalEvent.OPENED),
                robust=True,
            )
            if account_ids:
                transaction.on_commit(
                    lambda: self._revoke_storage(session.pk, account_ids), robust=True
                )
        return True

    @staticmethod
    def _recipients(
        session: Session, request: ApprovalRequest, node: HumanApprovalNode
    ) -> list[ApprovalRecipient]:
        # Members who left the org since the flow was saved are not asked.
        member_ids = OrgApproverDirectory(session.graph.org_id).active_member_ids(
            user.pk for user in node.approver_users.all()
        )
        return [
            ApprovalRecipient(session=session, request=request, user_id=user_id)
            for user_id in sorted(member_ids)
        ]

    @staticmethod
    def _revoke_storage(session_id: int, account_ids: list[int]) -> None:
        from storage_credentials.services.session_credential_service import (
            session_credential_service,
        )

        session_credential_service.revoke_for_session(session_id, account_ids=account_ids)
