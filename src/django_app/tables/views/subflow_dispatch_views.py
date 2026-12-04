from drf_spectacular.utils import extend_schema
from rbac.access.gates import IsSystemApiKeyAuthenticated
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView
from tables.serializers.subflow_dispatch_serializers import (
    SubflowDispatchRequestSerializer,
    SubflowDispatchResultSerializer,
)
from tables.services.subflow_dispatch_service import (
    DispatchError,
    DispatchResult,
    SubflowDispatchService,
)
from tables.swagger_schemas.subflow_dispatch_schemas import SUBFLOW_DISPATCH_POST
from user_audit.read_only import not_a_user_change

# A result that did not start and is not listed here is a failed start: 400.
_STATUS_BY_ERROR = {
    DispatchError.PARENT_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    DispatchError.NODE_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    DispatchError.SUBFLOW_NOT_FOUND: status.HTTP_404_NOT_FOUND,
    DispatchError.PARENT_NOT_RUNNING: status.HTTP_409_CONFLICT,
    DispatchError.LIMIT_REACHED: status.HTTP_409_CONFLICT,
    DispatchError.RUN_REFUSED: status.HTTP_503_SERVICE_UNAVAILABLE,
    DispatchError.PLUGIN_CANNOT_START_FLOWS: status.HTTP_503_SERVICE_UNAVAILABLE,
}


class SubflowDispatchAPIView(APIView):
    """Crew's call to start a Subflow node's flow without waiting for it. The SYSTEM key is
    superadmin, so the service carries the org scoping: the child flow comes from the node
    row and must be in the session's org, never from the caller."""

    permission_classes = [IsSystemApiKeyAuthenticated]
    uses_organization_context = False

    @extend_schema(**SUBFLOW_DISPATCH_POST)
    @not_a_user_change
    def post(self, request, session_id: int):
        serializer = SubflowDispatchRequestSerializer(data=request.data)
        if not serializer.is_valid():
            # Crew reads the result body for every answer, so not DRF's error shape.
            return self._respond(
                DispatchResult(started=False, session_id=None, error=DispatchError.INVALID_REQUEST)
            )
        result = SubflowDispatchService().dispatch(
            session_id,
            serializer.validated_data["node_id"],
            serializer.validated_data["input"],
        )
        return self._respond(result)

    @staticmethod
    def _respond(result: DispatchResult) -> Response:
        if result.started:
            response_status = status.HTTP_201_CREATED
        else:
            response_status = _STATUS_BY_ERROR.get(result.error, status.HTTP_400_BAD_REQUEST)
        return Response(SubflowDispatchResultSerializer(result).data, status=response_status)
