import redis
from django.utils import timezone
from src.shared.models import CrewEnvelope, Decision, ResumeData
from tables.models import (
    ApprovalRequest,
    Session,
    SessionCheckpoint,
    SessionTrigger,
    StartNode,
)
from tables.services.approvals.checkpoint_cipher import CheckpointCipher
from tables.services.approvals.waiting_sessions import PausedSessionStopper
from tables.services.redis_service import RedisService
from tables.services.run_admission import (
    RunAdmissionRefusedError,
    RunKind,
    RunSubject,
    assert_run_admitted,
)
from tables.services.secrets import UndeclaredSecretError, secret_declaration_validator
from tables.services.session_manager_service import SessionManagerService
from tables.services.session_run.session_run_publisher import SessionLeftPendingError
from tables.services.session_token_usage import SessionTokenUsageCounter
from utils.logger import logger

NOT_RESUMABLE_REASON = "The paused session can no longer be resumed."


class ResumeSessionService:
    """Sends a decided session back to crew, which continues it from its checkpoint."""

    def __init__(
        self,
        session_manager_service: SessionManagerService | None = None,
        cipher: CheckpointCipher | None = None,
    ) -> None:
        self._session_manager_service = session_manager_service or SessionManagerService()
        self._cipher = cipher or CheckpointCipher()

    def resume(self, session_id: int) -> None:
        """Publish the `pending` session `session_id` with its checkpoint and decision.

        Builds from the live flow, as a start does, but never rebuilds the run variables:
        they are in the checkpoint, and persistent variables are merged only at start.
        Never raises: it runs after the decision committed, so a failure ends the session
        as `error` (or `stop` when admission refuses it) instead of reaching the caller.
        Left `pending` when no crew instance received it or Redis failed, for the
        resume-retry sweep; the publisher has then revoked the storage accounts it issued
        for this attempt, as it has when a stop landed during the resume.
        """
        session = (
            Session.objects.select_related("graph__org")
            .filter(pk=session_id, status=Session.SessionStatus.PENDING)
            .first()
        )
        if session is None or session.graph is None:
            logger.warning("Session {} is not pending a resume; nothing published.", session_id)
            return
        try:
            admission = assert_run_admitted(
                RunSubject(RunKind.FLOW, session.graph_id, session.graph.org_id)
            )
            violations = secret_declaration_validator.violations(graph_id=session.graph_id)
            if violations:
                raise UndeclaredSecretError(
                    "Session aborted: " + " ".join(violation.describe() for violation in violations)
                )
            resume = self._resume_data(session)
            if resume is None:
                self._mark_error(session, NOT_RESUMABLE_REASON)
                return
            SessionTokenUsageCounter(RedisService().redis_client).seed_if_missing(
                session.pk, session.token_usage
            )
            published = self._session_manager_service.run_publisher().publish(
                session,
                admission=admission,
                start_node=StartNode.objects.filter(graph_id=session.graph_id).first(),
                run_type=self._run_type(session),
                token_budget=session.token_budget,
                resume=resume,
            )
        except RunAdmissionRefusedError as refusal:
            self._stop_refused(session, refusal)
            return
        except SessionLeftPendingError as left:
            logger.info("Resume of session {} not published: {}", session.pk, left)
            return
        except redis.RedisError as error:
            # Redis may be back by the next sweep, which sends the resume again.
            logger.opt(exception=error).warning(
                "Resume of session {} was not published; left pending for a retry", session.pk
            )
            return
        except Exception as error:
            logger.opt(exception=error).error("Session {} could not be resumed", session.pk)
            self._mark_error(session, f"The session could not be resumed: {error}")
            return
        if published.received_count == 0:
            logger.warning(
                "Resume of session {} was published, but no crew instance is listening.",
                session.pk,
            )

    def _resume_data(self, session: Session) -> ResumeData | None:
        checkpoint = SessionCheckpoint.objects.filter(session=session).first()
        decided = (
            ApprovalRequest.objects.filter(
                session=session, status__in=ApprovalRequest.RESUMABLE_STATUSES
            )
            .order_by("-decided_at")
            .first()
        )
        if checkpoint is None or decided is None or decided.decision is None:
            logger.error("Session {} has no checkpoint or decided request to resume", session.pk)
            return None
        return ResumeData(
            checkpoint=self._cipher.decrypt(checkpoint.encrypted_data),
            checkpoint_format=checkpoint.checkpoint_format,
            decision=Decision.model_validate(decided.decision),
            envelope=CrewEnvelope.model_validate(checkpoint.crew_envelope),
        )

    @staticmethod
    def _run_type(session: Session) -> str:
        return (
            SessionTrigger.objects.filter(session_id=session.pk)
            .values_list("trigger_type", flat=True)
            .first()
            or ""
        )

    @staticmethod
    def _stop_refused(session: Session, refusal: RunAdmissionRefusedError) -> None:
        PausedSessionStopper().stop(
            [session.pk], reason=str(refusal.detail), from_status=Session.SessionStatus.PENDING
        )
        # Accounts may have been issued before the re-check refused the run.
        from storage_credentials.services.session_credential_service import (
            session_credential_service,
        )

        session_credential_service.revoke_for_session(session.pk)

    @staticmethod
    def _mark_error(session: Session, reason: str) -> None:
        now = timezone.now()
        status_data = {"reason": reason}
        # Only while still pending: a stop or crew's own status may have landed meanwhile.
        updated = Session.objects.filter(
            pk=session.pk, status=Session.SessionStatus.PENDING
        ).update(
            status=Session.SessionStatus.ERROR,
            status_data=status_data,
            status_updated_at=now,
            finished_at=now,
        )
        if updated:
            RedisService().publish_session_status(
                session.pk, Session.SessionStatus.ERROR, status_data
            )
