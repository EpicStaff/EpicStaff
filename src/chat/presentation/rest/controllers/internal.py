import json
import time
from uuid import UUID

from application.orchestrators.conversation import ConversationOrchestrator
from application.orchestrators.retention import RetentionOrchestrator
from common.utils import INTEGER_COLUMN_MAX
from domain.enums import RUN_NOTICE_STATUSES, TERMINAL_RUN_STATUSES
from domain.errors import UnknownRunError
from infrastructure.callback_verifier import (
    SESSION_ID_HEADER,
    SIGNATURE_HEADER,
    TIMESTAMP_HEADER,
    verify,
)
from litestar import Controller, Request, delete, get, post, status_codes
from litestar.exceptions import ClientException
from litestar.params import Parameter
from pydantic import ValidationError

from presentation.rest.guards import internal_api_key_guard
from presentation.rest.schemas import internal as schemas


class InternalController(Controller):
    """Reachable only inside the compose network (nginx answers 404 for /chat/internal/).

    Django's session callbacks are signed per run; the retention routes carry
    CHAT_INTERNAL_API_KEY: the manager's nightly job, and Django's organization delete, which
    counts an organization's conversations for its preview and purges them once it commits.
    """

    path = "/chat/internal/v1"
    tags = ("Internal",)

    @post(
        path="/session-callbacks/{run_id:uuid}",
        status_code=status_codes.HTTP_200_OK,
        summary="Signed completion callback or session notice from Django",
    )
    async def session_callback(
        self, request: Request, run_id: UUID, conversations: ConversationOrchestrator
    ) -> dict[str, str]:
        """Apply a run's result, or a notice that it waits for a person (`wait_for_user`).

        The run id comes from the URL the chat handed Django at start. The session id is bound
        to the run on first sight, so the callback works even when Django's start response never
        reached the chat. Unknown run → 404, so Django retries. A notice answers like a result:
        applied, or ignored when stale or late.
        """
        raw_session_id = request.headers.get(SESSION_ID_HEADER)
        if not raw_session_id or not (raw_session_id.isascii() and raw_session_id.isdigit()):
            raise ClientException(f"{SESSION_ID_HEADER} header is required.")
        session_id = int(raw_session_id)
        body = await request.body()
        receipt = await conversations.receipt(run_id)
        if receipt is None:
            raise UnknownRunError()
        if not receipt.secret:
            # Already applied, or refused at start: no secret left to verify against. 200 stops retries.
            return {"result": "ignored"}
        verify(
            receipt.secret,
            request.headers.get(TIMESTAMP_HEADER),
            body,
            request.headers.get(SIGNATURE_HEADER),
            now=int(time.time()),
            max_skew_seconds=request.app.state.settings.CHAT_CALLBACK_MAX_SKEW,
        )
        try:
            payload = json.loads(body)
        except ValueError as error:
            raise ClientException("Body is not JSON.") from error
        if (
            not isinstance(payload, dict)
            or payload.get("session_id") != session_id
            or not isinstance(payload.get("status"), str)
        ):
            raise ClientException("Body does not describe the session named in the header.")
        if payload["status"] in RUN_NOTICE_STATUSES:
            try:
                notice = schemas.RunNoticeInput.model_validate(payload)
            except ValidationError as error:
                raise ClientException("Body is not a valid session notice.") from error
            outcome = await conversations.apply_run_notice(
                run_id,
                session_id,
                sequence=notice.sequence,
                paused_at=notice.changed_at,
                expires_at=notice.expires_at,
            )
            return {"result": outcome.value}
        if payload["status"] not in TERMINAL_RUN_STATUSES:
            raise ClientException(
                f"status must be one of {sorted(TERMINAL_RUN_STATUSES | RUN_NOTICE_STATUSES)}."
            )
        outcome = await conversations.apply_run_result(
            run_id,
            session_id,
            payload["status"],
            payload.get("end_node_result"),
            payload.get("token_usage") or {},
        )
        return {"result": outcome.value}

    @post(
        path="/retention/purge",
        status_code=status_codes.HTTP_200_OK,
        summary="Delete an organization's closed conversations inactive since before a cutoff",
        guards=[internal_api_key_guard],
    )
    async def purge_conversations(
        self, data: schemas.RetentionPurgeInput, retention: RetentionOrchestrator
    ) -> dict[str, int]:
        """For the manager's nightly retention job: deletes closed conversations only; messages,
        events, visitor tokens and callback receipts go with their conversation."""
        deleted = await retention.purge_conversations(data.org_id, data.older_than)
        return {"deleted": deleted}

    @get(
        path="/organizations/{org_id:int}",
        summary="Count what the chat holds for an organization",
        guards=[internal_api_key_guard],
    )
    async def count_organization(
        self,
        retention: RetentionOrchestrator,
        org_id: int = Parameter(ge=1, le=INTEGER_COLUMN_MAX),
    ) -> dict[str, int]:
        """For Django's organization delete preview: the conversations a purge would delete."""
        return {"conversations": await retention.count_organization_conversations(org_id)}

    @delete(
        path="/organizations/{org_id:int}",
        status_code=status_codes.HTTP_200_OK,
        summary="Delete everything the chat holds for an organization EpicStaff has deleted",
        guards=[internal_api_key_guard],
    )
    async def purge_organization(
        self,
        retention: RetentionOrchestrator,
        org_id: int = Parameter(ge=1, le=INTEGER_COLUMN_MAX),
    ) -> dict[str, int]:
        """Desks, conversations with everything they own, operator aliases and display names,
        usage and visitor numbers. The caller has deleted the org in EpicStaff."""
        return {"deleted": await retention.purge_organization(org_id)}
