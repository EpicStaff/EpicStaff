from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import redis
from src.shared.models import ResumeData, SessionData
from tables.models import Session, StartNode
from tables.services.redis_service import RedisService
from tables.services.run_admission import RunAdmission, assert_still_admitted

if TYPE_CHECKING:
    from storage_credentials.services.session_credential_service import (
        SessionStorageCredentials,
    )


@dataclass(frozen=True)
class PreparedRun:
    session: Session
    session_data: SessionData
    storage_accounts: "SessionStorageCredentials"


@dataclass(frozen=True)
class PublishedRun:
    session_data: SessionData
    # How many crew instances received the session; 0 means none is listening.
    received_count: int


class SessionLeftPendingError(Exception):
    """The session left `pending` (a stop, say) while it was built; nothing was published."""

    def __init__(self, status: str):
        super().__init__(f"The session is {status}, no longer pending.")
        self.status = status


class SessionRunPublisher:
    """Build a session's `SessionData` from the live flow and publish it to crew.

    The steps a start and a resume share: the build, fresh storage accounts, the
    admission and status re-checks and the publish. The caller owns the checks before
    them (run admission, declared secrets) and what happens to the session when a step
    raises or no crew instance received it.

    A start prepares in its caller's transaction and sends after that transaction
    commits (crew looks the session row up at once); a resume does both at once with
    `publish`.
    """

    def __init__(
        self,
        *,
        build_session_data: Callable[..., SessionData],
        redis_service: RedisService,
    ) -> None:
        self._build_session_data = build_session_data
        self._redis_service = redis_service

    def publish(
        self,
        session: Session,
        *,
        admission: RunAdmission,
        start_node: StartNode | None,
        run_type: str,
        token_budget: int | None,
        resume: ResumeData | None = None,
    ) -> PublishedRun:
        """Prepare `session`, then send it to crew; with `resume`, crew continues it.

        Raises:
            RunAdmissionRefusedError: Admission was withdrawn while the session was built;
                nothing is published, but storage accounts may have been issued.
            SessionLeftPendingError: The session is no longer `pending`; nothing is
                published.
            redis.RedisError: The publish failed.
        """
        prepared = self.prepare(
            session,
            start_node=start_node,
            run_type=run_type,
            token_budget=token_budget,
            resume=resume,
        )
        return self.send(prepared, admission=admission)

    def prepare(
        self,
        session: Session,
        *,
        start_node: StartNode | None,
        run_type: str,
        token_budget: int | None,
        resume: ResumeData | None = None,
    ) -> PreparedRun:
        """Build the `SessionData` of `session` and issue its storage accounts.

        With `resume`, the build does not refuse Human approval nodes without active
        approvers. `session.graph` must be loaded with its `org`: issuing storage accounts
        reads it.
        """
        session_data = self._build_session_data(
            session=session,
            start_node=start_node,
            token_budget=token_budget,
            run_type=run_type,
            is_resume=resume is not None,
        )
        session_data.resume = resume

        from storage_credentials.services.session_credential_service import (
            session_credential_service,
        )

        storage_accounts = session_credential_service.issue_session_accounts(
            session_data=session_data,
            session_orm=session,
            org=session.graph.org,
        )
        return PreparedRun(
            session=session, session_data=session_data, storage_accounts=storage_accounts
        )

    def send(self, prepared: PreparedRun, *, admission: RunAdmission) -> PublishedRun:
        """Publish a prepared session to crew.

        The storage accounts `prepare` issued are revoked again when crew does not get
        the session: the status re-check refuses it, Redis fails, or no crew instance
        received it. An admission refusal leaves them to the caller.

        Raises:
            RunAdmissionRefusedError: Admission was withdrawn since it was granted;
                nothing is published.
            SessionLeftPendingError: The session is no longer `pending`; nothing is
                published.
            redis.RedisError: The publish failed.
        """
        from storage_credentials.services.session_credential_service import (
            session_credential_service,
        )

        session = prepared.session
        storage_accounts = prepared.storage_accounts
        # Again just before crew hears of the session: a suspension that committed
        # while it was being built must not reach crew.
        assert_still_admitted(admission)
        try:
            # A stop, which Django ends alone while the session is pending, may have
            # committed while the session was built; crew must not start it.
            current_status = (
                Session.objects.filter(pk=session.pk).values_list("status", flat=True).first()
            )
            if current_status != Session.SessionStatus.PENDING:
                raise SessionLeftPendingError(current_status)
            received_count = self._redis_service.publish_session_data(
                session_data=prepared.session_data,
                org_id=session.graph.org_id,
                storage_credentials=storage_accounts.default,
                storage_credentials_by_grant=storage_accounts.by_grant,
            )
        except (SessionLeftPendingError, redis.RedisError):
            session_credential_service.revoke_issued_session_accounts(session.pk, storage_accounts)
            raise
        if received_count == 0:
            session_credential_service.revoke_issued_session_accounts(session.pk, storage_accounts)
        return PublishedRun(session_data=prepared.session_data, received_count=received_count)
