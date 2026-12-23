from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.db.models import F
from django.utils import timezone
from tables.models import ApprovalRequest, Session
from tables.services.redis_service import RedisService
from tables.services.session_run.resume_session_service import ResumeSessionService
from utils.logger import logger

MAX_RESUME_ATTEMPTS = 5
GIVE_UP_REASON = "The session could not be resumed after the decision."


class ResumeRetryService:
    """Sends a decided session's resume to crew again when crew never picked it up."""

    def retry(self, request_id: int) -> None:
        """Publish the resume of request `request_id`'s session again, or give up.

        Acts only while the session is still `pending`, the request is its newest one and
        was decided (`cancelled` never resumes), and the retry is due by the rule of
        `REQUESTS_TO_RETRY_SQL`: a sweep that read the request before another one retried
        it does nothing. Each retry counts in `resume_attempts`; once
        `MAX_RESUME_ATTEMPTS` were made, the session ends as `error` instead. The session
        and the request are locked in that order, as a decision and a stop lock them, so a
        stop meanwhile wins and nothing is sent.
        """
        session_id = (
            ApprovalRequest.objects.filter(pk=request_id)
            .values_list("session_id", flat=True)
            .first()
        )
        if session_id is None:
            logger.warning("Approval request {} no longer exists; no resume to retry", request_id)
            return
        with transaction.atomic():
            session = (
                Session.objects.select_for_update(no_key=True, of=("self",))
                .only("pk", "status")
                .filter(pk=session_id)
                .first()
            )
            approval = ApprovalRequest.objects.select_for_update().filter(pk=request_id).first()
            if session is None or approval is None or not self._resume_is_lost(session, approval):
                return
            if not self._retry_is_due(approval):
                logger.info("Resume of session {} is not due again yet", session_id)
                return
            if approval.resume_attempts >= MAX_RESUME_ATTEMPTS:
                self._give_up(session_id)
                return
            ApprovalRequest.objects.filter(pk=request_id).update(
                resume_attempts=F("resume_attempts") + 1
            )
            transaction.on_commit(lambda: ResumeSessionService().resume(session_id), robust=True)
        logger.info(
            "Resume of session {} sent again (attempt {})",
            session_id,
            approval.resume_attempts + 1,
        )

    @staticmethod
    def _resume_is_lost(session: Session, approval: ApprovalRequest) -> bool:
        # A newer request means the session ran and paused again since this decision.
        return (
            session.status == Session.SessionStatus.PENDING
            and approval.status in ApprovalRequest.RESUMABLE_STATUSES
            and not ApprovalRequest.objects.filter(
                session_id=session.pk, pk__gt=approval.pk
            ).exists()
        )

    @staticmethod
    def _retry_is_due(approval: ApprovalRequest) -> bool:
        # The same rule as REQUESTS_TO_RETRY_SQL: the n-th entry is due
        # retry_after * n(n + 1) / 2 after the decision.
        entry = approval.resume_attempts + 1
        wait = timedelta(
            seconds=settings.SESSION_RESUME_RETRY_AFTER_SECONDS * entry * (entry + 1) // 2
        )
        return approval.decided_at + wait <= timezone.now()

    @staticmethod
    def _give_up(session_id: int) -> None:
        now = timezone.now()
        status_data = {"reason": GIVE_UP_REASON}
        Session.objects.filter(pk=session_id).update(
            status=Session.SessionStatus.ERROR,
            status_data=status_data,
            status_updated_at=now,
            finished_at=now,
        )
        transaction.on_commit(
            lambda: RedisService().publish_session_status(
                session_id, Session.SessionStatus.ERROR, status_data
            ),
            robust=True,
        )
        logger.warning(
            "Session {} gave up after {} resume attempts", session_id, MAX_RESUME_ATTEMPTS
        )
