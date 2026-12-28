from django.conf import settings
from drf_spectacular.utils import OpenApiResponse, extend_schema
from pydantic import ValidationError as PydanticValidationError
from rbac.access.gates import IsSystemApiKeyAuthenticated
from rest_framework import status
from rest_framework.exceptions import ValidationError
from rest_framework.parsers import BaseParser
from rest_framework.response import Response
from rest_framework.views import APIView
from src.shared.models import PauseRequest
from tables.exceptions import CheckpointTooLargeError
from tables.serializers.approval_serializers import SessionPauseSerializer
from tables.services.approvals.pause_service import SessionPauseService
from user_audit.read_only import not_a_user_change


class PauseRequestParser(BaseParser):
    """Parse the pause body straight into a `PauseRequest`, up to `SESSION_CHECKPOINT_MAX_BYTES`.

    Not a `JSONParser` subclass: DRF hands those `request.body`, which Django caps at
    `DATA_UPLOAD_MAX_MEMORY_SIZE` (2.5 MB), far below a checkpoint's limit. Reading the
    stream skips that cap, and validating the JSON once with Pydantic keeps a single
    copy of the checkpoint in memory.
    """

    media_type = "application/json"

    def parse(self, stream, media_type=None, parser_context=None) -> PauseRequest:
        limit = settings.SESSION_CHECKPOINT_MAX_BYTES
        # One byte over the limit is enough to know the body is too large.
        body = stream.read(limit + 1)
        if len(body) > limit:
            raise CheckpointTooLargeError()
        try:
            return PauseRequest.model_validate_json(body)
        except PydanticValidationError as error:
            raise ValidationError(_field_errors(error)) from error


def _field_errors(error: PydanticValidationError) -> dict[str, list[str]]:
    field_errors: dict[str, list[str]] = {}
    for item in error.errors():
        field = ".".join(str(part) for part in item["loc"]) or "non_field_errors"
        field_errors.setdefault(field, []).append(item["msg"])
    return field_errors


class SessionPauseAPIView(APIView):
    """Crew's call when a session reaches a Human approval node.

    The SYSTEM key is superadmin, so the service carries the org scoping: the node must
    belong to the session's own flow, never one the caller names elsewhere.
    """

    permission_classes = [IsSystemApiKeyAuthenticated]
    parser_classes = [PauseRequestParser]
    uses_organization_context = False

    @extend_schema(
        request=SessionPauseSerializer,
        responses={
            201: OpenApiResponse(description="Stored; the session now waits for approval."),
            200: OpenApiResponse(description="This interrupt was stored before; nothing changed."),
            404: OpenApiResponse(description="No such session or node."),
            409: OpenApiResponse(description="`session_not_running`: crew drops the session."),
            413: OpenApiResponse(description="`checkpoint_too_large`: crew ends the session."),
        },
    )
    @not_a_user_change
    def post(self, request, session_id: int):
        # Before the body is read: a body over the limit is never parsed.
        content_length = str(request.META.get("CONTENT_LENGTH") or "0")
        if content_length.isdigit() and int(content_length) > settings.SESSION_CHECKPOINT_MAX_BYTES:
            raise CheckpointTooLargeError()
        pause = request.data
        # DRF does not call the parser for an empty body; it hands over an empty dict.
        if not isinstance(pause, PauseRequest):
            raise ValidationError({"non_field_errors": ["The request body is empty."]})
        created = SessionPauseService().pause(session_id, pause)
        return Response(status=status.HTTP_201_CREATED if created else status.HTTP_200_OK)
