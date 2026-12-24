from datetime import datetime

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound
from src.shared.models import DecidedBy, Decision, UserAction
from src.shared.runtime_node_name import runtime_node_name_to_label
from tables.exceptions import (
    ApprovalAlreadyDecidedError,
    DecisionDoesNotFitFormError,
    SessionNotWaitingError,
)
from tables.models import ApprovalRequest, ApprovalResponseType, Graph, Session
from tables.models.user import User
from tables.services.approvals.approval_events import ApprovalEvent, ApprovalEventPublisher
from tables.services.approvals.approver_directory import member_display_name
from tables.services.session_callbacks.service import SessionCallbackService
from tables.services.session_run.resume_session_service import ResumeSessionService
from user_audit.actor import Actor
from user_audit.recorder import record_user_action
from user_audit.targets import TargetDescription, target_type
from utils.logger import logger

TIMEOUT_DISPLAY_NAME = "Timeout"
SYSTEM_ACTOR = Actor(user_id=None, email="", api_key_name=None)


class ApprovalDecisionService:
    """Decide approval requests, by a member or by their deadline, and resume the session."""

    def decide(
        self,
        *,
        request_id: int,
        org_id: int,
        user: User,
        decision: str | None,
        answer: str | list[str] | None,
        comment: str | None,
        other_answer: str | None = None,
    ) -> ApprovalRequest:
        """Decide the request, set its session `pending` and resume it after the commit.

        The first decision wins: the session and the request are locked (in that order,
        as a stop locks them), and a request that left `pending` is refused. The decision
        is recorded in the user-action audit as `approved`, `rejected` or `answered`.

        Args:
            decision: `approved` or `rejected` for a Boolean form, None for the others.
            answer: The list of options of a Choices form or the text of a Text form, None
                for a Boolean one; the caller has checked it against the request's options.
            other_answer: The approver's own text on a Choices form that offers "Other",
                given instead of `answer`; stored as the only option picked.

        Raises:
            NotFound: No such request in `org_id`, or `user` is not one of its approvers.
            ApprovalAlreadyDecidedError: Decided, timed out or cancelled before.
            SessionNotWaitingError: The request is open but its session no longer waits.
            DecisionDoesNotFitFormError: `decision`, `answer` and `other_answer` do not fit
                the form.
        """
        session_id = (
            ApprovalRequest.objects.listing_member(org_id=org_id, user_id=user.pk)
            .filter(pk=request_id)
            .values_list("session_id", flat=True)
            .first()
        )
        if session_id is None:
            raise NotFound()

        with transaction.atomic():
            session, approval = self._lock(session_id, request_id)
            if approval.status != ApprovalRequest.Status.PENDING:
                raise ApprovalAlreadyDecidedError(
                    status=approval.status,
                    decided_by_display=(approval.decision or {}).get("decided_by_display"),
                )
            if session.status != Session.SessionStatus.WAIT_FOR_USER:
                raise SessionNotWaitingError()
            status, stored_answer, other_option_selected = self._outcome(
                approval, decision=decision, answer=answer, other_answer=other_answer
            )

            now = timezone.now()
            comment = comment or None
            self._close(
                approval,
                status=status,
                decision=Decision(
                    decision=status.value,
                    answer=stored_answer,
                    other_option_selected=other_option_selected,
                    comment=comment,
                    decided_by=DecidedBy(kind="member", user_id=user.pk),
                    decided_by_display=member_display_name(user),
                    decided_at=now,
                ),
                decided_by_user=user,
                now=now,
            )
            self._record(approval, org_id=org_id, flow=session.graph)

        return ApprovalRequest.objects.with_flow().get(pk=request_id)

    def time_out(self, request_id: int) -> bool:
        """Time out the request when it is still open past its deadline, and resume its session.

        Takes the same locks as `decide`, so whichever comes first wins and the other
        changes nothing. The session resumes after the commit on the node's Timeout route.
        Recorded in the user-action audit as `timed_out` by the system.

        Returns:
            True when timed out now; False when the request or its session is gone (also
            when deleted while this runs), the request is no longer `pending`, has no
            deadline or its deadline has not passed, or the session is not `wait_for_user`.
        """
        session_id = (
            ApprovalRequest.objects.filter(pk=request_id)
            .values_list("session_id", flat=True)
            .first()
        )
        if session_id is None:
            return False

        with transaction.atomic():
            try:
                session, approval = self._lock(session_id, request_id)
            except (Session.DoesNotExist, ApprovalRequest.DoesNotExist):
                logger.info(
                    "Approval request {} or its session {} was deleted before it could time out",
                    request_id,
                    session_id,
                )
                return False
            now = timezone.now()
            if (
                approval.status != ApprovalRequest.Status.PENDING
                or approval.expires_at is None
                or approval.expires_at > now
            ):
                return False
            if session.status != Session.SessionStatus.WAIT_FOR_USER:
                logger.warning(
                    "Approval request {} is open past its deadline but session {} is {}; "
                    "not timing it out",
                    request_id,
                    session_id,
                    session.status,
                )
                return False

            self._close(
                approval,
                status=ApprovalRequest.Status.TIMED_OUT,
                decision=Decision(
                    decision="timeout",
                    answer=None,
                    comment=None,
                    decided_by=DecidedBy(kind="system", user_id=None),
                    decided_by_display=TIMEOUT_DISPLAY_NAME,
                    decided_at=now,
                ),
                decided_by_user=None,
                now=now,
            )
            self._record(
                approval, org_id=session.graph.org_id, flow=session.graph, actor=SYSTEM_ACTOR
            )
        return True

    @staticmethod
    def _lock(session_id: int, request_id: int) -> tuple[Session, ApprovalRequest]:
        # The session first, then the request: the order a stop locks them in.
        session = (
            Session.objects.select_for_update(no_key=True, of=("self",))
            .select_related("graph")
            .only("pk", "status", "graph", "graph__name", "graph__org_id")
            .get(pk=session_id)
        )
        approval = (
            ApprovalRequest.objects.select_for_update(of=("self",))
            .select_related("node")
            .get(pk=request_id)
        )
        return session, approval

    @staticmethod
    def _close(
        approval: ApprovalRequest,
        *,
        status: ApprovalRequest.Status,
        decision: Decision,
        decided_by_user: User | None,
        now: datetime,
    ) -> None:
        """Store the outcome, set the session `pending` and resume it after the commit.

        A "session paused" notice not yet sent to the callback receiver is dropped; the
        receiver learns of the resume from its own status poll. After the commit the
        approvers also get the request's `closed` approval event.
        """
        approval.decision = decision.model_dump(mode="json")
        approval.status = status
        approval.decided_by_user = decided_by_user
        approval.decision_comment = decision.comment
        approval.decided_at = now
        approval.save(
            update_fields=[
                "decision",
                "status",
                "decided_by_user",
                "decision_comment",
                "decided_at",
            ]
        )
        session_id = approval.session_id
        Session.objects.filter(pk=session_id).update(
            status=Session.SessionStatus.PENDING, status_updated_at=now
        )
        SessionCallbackService.drop_notice(session_id)
        request_id = approval.pk
        transaction.on_commit(
            lambda: ApprovalEventPublisher().publish([request_id], ApprovalEvent.CLOSED),
            robust=True,
        )
        transaction.on_commit(lambda: ResumeSessionService().resume(session_id), robust=True)

    @staticmethod
    def _outcome(
        approval: ApprovalRequest,
        *,
        decision: str | None,
        answer: str | list[str] | None,
        other_answer: str | None,
    ) -> tuple[ApprovalRequest.Status, bool | str | list[str], bool | None]:
        """The request's new status, its answer and whether "Other" was picked.

        A Boolean answer is True when approved. Only a Choices request can offer "Other";
        whether it was picked is None on any request that does not offer it.
        """
        boolean_decisions = (ApprovalRequest.Status.APPROVED, ApprovalRequest.Status.REJECTED)
        if approval.response_type == ApprovalResponseType.BOOLEAN:
            if decision not in boolean_decisions or answer is not None or other_answer is not None:
                raise DecisionDoesNotFitFormError()
            return (
                ApprovalRequest.Status(decision),
                decision == ApprovalRequest.Status.APPROVED,
                None,
            )
        if decision is not None or (answer is None) == (other_answer is None):
            raise DecisionDoesNotFitFormError()
        offers_other = (
            approval.response_type == ApprovalResponseType.CHOICES and approval.allow_other_answer
        )
        if other_answer is not None:
            if not offers_other:
                raise DecisionDoesNotFitFormError()
            return ApprovalRequest.Status.ANSWERED, [other_answer], True
        other_option_selected = False if offers_other else None
        return ApprovalRequest.Status.ANSWERED, answer, other_option_selected

    @staticmethod
    def _record(
        approval: ApprovalRequest, *, org_id: int, flow: Graph, actor: Actor | None = None
    ) -> None:
        # Named after its node, as the approver saw it; the node may have been deleted since.
        record_user_action(
            action=UserAction(approval.status),
            org_id=org_id,
            target_description=TargetDescription(
                type=target_type(ApprovalRequest),
                id=str(approval.pk),
                name=(
                    approval.node.node_name
                    if approval.node
                    else runtime_node_name_to_label(approval.runtime_node_name)
                ),
            ),
            parent=flow,
            actor=actor,
        )
