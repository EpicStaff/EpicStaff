from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import NotFound
from src.shared.models import DecidedBy, Decision, UserAction
from tables.exceptions import (
    ApprovalAlreadyDecidedError,
    DecisionDoesNotFitFormError,
    SessionNotWaitingError,
)
from tables.models import ApprovalRequest, ApprovalResponseType, Graph, Session
from tables.models.user import User
from tables.services.approvals.approver_directory import member_display_name
from tables.services.session_run.resume_session_service import ResumeSessionService
from user_audit.recorder import record_user_action
from user_audit.targets import TargetDescription, target_type


class ApprovalDecisionService:
    """Records a listed member's decision in the app and sends the session back to crew."""

    def decide(
        self,
        *,
        request_id: int,
        org_id: int,
        user: User,
        decision: str | None,
        answer: str | list[str] | None,
        comment: str | None,
    ) -> ApprovalRequest:
        """Decide the request, set its session `pending` and resume it after the commit.

        The first decision wins: the session and the request are locked (in that order,
        as a stop locks them), and a request that left `pending` is refused. The decision
        is recorded in the user-action audit as `approved`, `rejected` or `answered`.

        Args:
            decision: `approved` or `rejected` for a Boolean form, None for the others.
            answer: The option(s) or text of a Choices or Text form, None for a Boolean
                one; the caller has checked it against the request's options.

        Raises:
            NotFound: No such request in `org_id`, or `user` is not one of its approvers.
            ApprovalAlreadyDecidedError: Decided, timed out or cancelled before.
            SessionNotWaitingError: The request is open but its session no longer waits.
            DecisionDoesNotFitFormError: `decision` and `answer` do not fit the form.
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
            session = (
                Session.objects.select_for_update(no_key=True, of=("self",))
                .select_related("graph")
                .only("pk", "status", "graph", "graph__name")
                .get(pk=session_id)
            )
            approval = (
                ApprovalRequest.objects.select_for_update(of=("self",))
                .select_related("node")
                .get(pk=request_id)
            )
            if approval.status != ApprovalRequest.Status.PENDING:
                raise ApprovalAlreadyDecidedError(
                    status=approval.status,
                    decided_by_display=(approval.decision or {}).get("decided_by_display"),
                )
            if session.status != Session.SessionStatus.WAIT_FOR_USER:
                raise SessionNotWaitingError()
            status, stored_answer = self._outcome(approval, decision=decision, answer=answer)

            now = timezone.now()
            comment = comment or None
            approval.decision = Decision(
                decision=status.value,
                answer=stored_answer,
                comment=comment,
                decided_by=DecidedBy(kind="member", user_id=user.pk),
                decided_by_display=member_display_name(user),
                decided_at=now,
            ).model_dump(mode="json")
            approval.status = status
            approval.decided_by_user = user
            approval.decision_comment = comment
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
            Session.objects.filter(pk=session_id).update(
                status=Session.SessionStatus.PENDING, status_updated_at=now
            )
            self._record(approval, org_id=org_id, flow=session.graph)
            transaction.on_commit(lambda: ResumeSessionService().resume(session_id), robust=True)

        return ApprovalRequest.objects.with_flow().get(pk=request_id)

    @staticmethod
    def _outcome(
        approval: ApprovalRequest, *, decision: str | None, answer: str | list[str] | None
    ) -> tuple[ApprovalRequest.Status, bool | str | list[str]]:
        """The request's new status and its answer; a Boolean answer is True when approved."""
        boolean_decisions = (ApprovalRequest.Status.APPROVED, ApprovalRequest.Status.REJECTED)
        if approval.response_type == ApprovalResponseType.BOOLEAN:
            if decision not in boolean_decisions or answer is not None:
                raise DecisionDoesNotFitFormError()
            return ApprovalRequest.Status(decision), decision == ApprovalRequest.Status.APPROVED
        if decision is not None or answer is None:
            raise DecisionDoesNotFitFormError()
        return ApprovalRequest.Status.ANSWERED, answer

    @staticmethod
    def _record(approval: ApprovalRequest, *, org_id: int, flow: Graph) -> None:
        # Named after its node, as the approver saw it; the node may have been deleted since.
        record_user_action(
            action=UserAction(approval.status),
            org_id=org_id,
            target_description=TargetDescription(
                type=target_type(ApprovalRequest),
                id=str(approval.pk),
                name=approval.node.node_name if approval.node else approval.runtime_node_name,
            ),
            parent=flow,
        )
