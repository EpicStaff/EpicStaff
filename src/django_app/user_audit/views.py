from django.contrib.auth import get_user_model
from drf_spectacular.utils import extend_schema
from rbac.access.gates import IsSystemApiKeyAuthenticated
from rbac.access.org_context import OrgContextService
from rest_framework import serializers, status
from rest_framework.exceptions import NotFound
from rest_framework.response import Response
from rest_framework.views import APIView
from src.shared.models import UserAction

from user_audit.actor import Actor
from user_audit.recorder import record_user_action
from user_audit.targets import TargetDescription

# What the chat service may record: the changes an operator makes to a desk.
CHAT_DESK_ACTIONS = (
    UserAction.CREATED,
    UserAction.UPDATED,
    UserAction.RENAMED,
    UserAction.DELETED,
    UserAction.PAUSED,
    UserAction.RESUMED,
    UserAction.KEY_ROTATED,
)
DESK_TARGET_TYPE = "desk"
# The chat service's limit for a desk name.
DESK_NAME_MAX_LENGTH = 255


class ServiceUserActionSerializer(serializers.Serializer):
    actor_user_id = serializers.IntegerField(min_value=1)
    org_id = serializers.IntegerField(min_value=1)
    action = serializers.ChoiceField(choices=[action.value for action in CHAT_DESK_ACTIONS])
    target_type = serializers.ChoiceField(choices=[DESK_TARGET_TYPE])
    target_id = serializers.CharField(max_length=64)
    target_name = serializers.CharField(max_length=DESK_NAME_MAX_LENGTH)
    previous_name = serializers.CharField(
        max_length=DESK_NAME_MAX_LENGTH, required=False, allow_null=True, default=None
    )


class ServiceUserActionView(APIView):
    """Records a user's action that another service (the chat service) carried out.

    The system key is superadmin, so this view checks the org itself: the actor must be an
    active user who may act in the active org the body names, or the answer is 404. The
    actor's email is read here, never taken from the caller.
    """

    permission_classes = [IsSystemApiKeyAuthenticated]
    uses_organization_context = False

    @extend_schema(
        summary="Record a user action another service carried out",
        description="System API key only. Records a chat desk change in the org's user-action "
        "audit trail, under the user who made it.",
        request=ServiceUserActionSerializer,
        responses={204: None},
    )
    def post(self, request):
        serializer = ServiceUserActionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        user = get_user_model().objects.filter(pk=data["actor_user_id"], is_active=True).first()
        if user is None or not OrgContextService().may_act_in(user, data["org_id"]):
            raise NotFound("No such member in this organization.")
        record_user_action(
            action=data["action"],
            org_id=data["org_id"],
            target_description=TargetDescription(
                type=data["target_type"], id=data["target_id"], name=data["target_name"]
            ),
            previous_name=data["previous_name"],
            actor=Actor(user_id=user.pk, email=user.email, api_key_name=None),
        )
        return Response(status=status.HTTP_204_NO_CONTENT)
