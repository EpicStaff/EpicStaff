from django.db import transaction
from django.forms.models import model_to_dict
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rbac.access.asserts import assert_org_permission
from rbac.access.principals import is_plugin_credential
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.fields import resolve_active_org_id
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from src.shared.models import UserAction
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.node_run_input_lock import NodeRunInputLock
from tables.swagger_schemas.default_config_schemas import (
    DEFAULT_MODELS_GET,
    DEFAULT_MODELS_PUT,
)
from user_audit.context import mark_request_handled
from user_audit.recorder import record_user_action

from ai_models.default_model_config import DefaultModelRole
from ai_models.models import DefaultModels
from ai_models.serializers.default_config_serializers import DefaultModelsSerializer


class BaseDefaultConfigAPIView(APIView):
    """Shared get/put for default config api views.

    Sets no permission gate: each subclass declares its own permission_classes
    and authorizes reads and writes itself.
    """

    model = None
    serializer = None

    def get_object(self):
        return get_object_or_404(self.model, pk=1)

    def get(self, request, *args, **kwargs):
        obj = self.get_object()
        serializer = self.serializer(obj, many=False, context={"request": request})
        return Response(serializer.data)

    def put(self, request, *args, **kwargs):
        obj = self.get_object()
        values_before = model_to_dict(obj)
        serializer = self.serializer(obj, data=request.data, context={"request": request})

        serializer.is_valid(raise_exception=True)
        self.perform_update(serializer)
        if model_to_dict(obj) != values_before:
            record_user_action(action=UserAction.UPDATED, org_id=obj.org_id, target=obj)
        else:
            mark_request_handled()
        return Response(serializer.data)

    def perform_update(self, serializer):
        serializer.save()


class DefaultModelsAPIView(BaseDefaultConfigAPIView):
    """The active organization's default models.

    Any member of the active organization may read them, and a plugin's service account
    with LLM config read; writing requires LLM config update permission in that
    organization.
    """

    permission_classes = [IsAuthenticated]
    rbac_resource_type = ResourceType.LLM_CONFIGS
    rbac_required_action = Permission.UPDATE
    model = DefaultModels
    serializer = DefaultModelsSerializer

    def get_object(self):
        return DefaultModels.load_for_org(resolve_active_org_id(self.request))

    @extend_schema(**DEFAULT_MODELS_GET)
    def get(self, request, *args, **kwargs):
        # A plugin holds only the access it declared; membership alone admits people.
        if is_plugin_credential(request):
            assert_org_permission(
                user=request.user,
                org_id=resolve_active_org_id(request),
                resource_type=self.rbac_resource_type,
                action=Permission.READ,
            )
        return super().get(request, *args, **kwargs)

    @extend_schema(**DEFAULT_MODELS_PUT)
    def put(self, request, *args, **kwargs):
        # Gate before get_object: loading the row creates it on first access.
        assert_org_permission(
            user=request.user,
            org_id=resolve_active_org_id(request),
            resource_type=self.rbac_resource_type,
            action=self.rbac_required_action,
        )
        return super().put(request, *args, **kwargs)

    @transaction.atomic
    def perform_update(self, serializer):
        """Save the defaults, unless the save changes a default nodes run on and the caller may not.

        Raises:
            MachineFileAccessDeniedError: The default agent or decision table config
                changes and the caller lacks a file action of a node that uses it.
        """
        default_models = serializer.instance
        # The lock judges the defaults as this save finds them.
        lock_org_checked_saves(default_models.org_id)
        default_models.refresh_from_db(
            from_queryset=DefaultModels.objects.select_for_update(no_key=True, of=("self",))
        )
        data = serializer.validated_data
        # Compared by id: the stored config is not read.
        changed_roles = [
            role
            for role in DefaultModelRole
            if role in data
            and getattr(data[role], "pk", None) != getattr(default_models, f"{role.value}_id")
        ]
        NodeRunInputLock(_ceiling_for_request(self.request)).assert_may_change_org_defaults(
            default_models.org_id, changed_roles
        )
        serializer.save()
