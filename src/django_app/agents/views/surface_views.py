from __future__ import annotations

from django.db import transaction
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import HasOrgPermission
from rbac.authorship import RENDER_FOR_NO_PERSON_CONTEXT_KEY, authorship_prefetches
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.entity_permission_mixins import _OptionalOwnerEntityPermissionMixin
from rbac.scoping.mixins import OrgScopedViewSetMixin
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.services.checked_save_locks import lock_org_checked_saves
from tables.services.machine_file_access.ceiling import _ceiling_for_request
from tables.services.machine_file_access.node_run_input_lock import NodeRunInputLock
from tables.services.machine_file_access.rows import _show_only_viewable_files
from tables.services.machine_file_access.surface_rows import _assert_surfaces_may_be_binned
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.secrets.secret_use_checks import check_surface_write
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from tables.views.secret_use import SecretUseCheckedViewSetMixin
from user_audit.read_only import reads_only

from agents.models.surface_models import SURFACE_CONTENT_PREFETCHES, Surface
from agents.serializers.surface_serializers import (
    SurfaceCombineRequestSerializer,
    SurfacePatchWriteSerializer,
    SurfaceReadSerializer,
    SurfaceUsageSerializer,
    SurfaceWriteSerializer,
)
from agents.services.surface_combine_service import SurfaceCombineService
from agents.services.surface_usage_service import SurfaceUsageService


class SurfaceViewSet(
    _OptionalOwnerEntityPermissionMixin,
    SecretUseCheckedViewSetMixin,
    OrgScopedViewSetMixin,
    RecycleBinActionsMixin,
    viewsets.ModelViewSet,
):
    """Surfaces of the active organization.

    Every action passes the resource-type check on surfaces. A surface owned by an
    agent also follows that agent (`_OptionalOwnerEntityPermissionMixin`): reading it
    needs View on the agent, any write and a restore from the bin Edit, and a surface
    of an agent the caller cannot view is not found, in the bin too. Giving a surface
    an owner agent, or another one, needs Edit on that agent (the serializer's field).
    A shared surface (no owner agent) is decided by the resource-type check alone.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.SURFACES
    rbac_action_map = {
        **DEFAULT_ACTION_MAP,
        **RECYCLE_BIN_ACTION_MAP,
        "combine": Permission.READ,
        "usage": Permission.READ,
    }
    recycle_bin_resource_key = RecycleBinSource.SURFACE
    secret_use_check = check_surface_write
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    owner_kind = "agent"
    owner_path = "owner_agent"
    queryset = Surface.objects.select_related(
        "org",
        "owner_agent",
    ).prefetch_related(*authorship_prefetches(), "labels", *SURFACE_CONTENT_PREFETCHES)

    def get_queryset(self):
        queryset = super().get_queryset()
        if self.action == "usage":
            # Usage reads only the surface and its owner; the detail prefetches would be wasted queries.
            return queryset.prefetch_related(None)
        return queryset

    @transaction.atomic
    def perform_destroy(self, instance):
        lock_org_checked_saves(instance.org_id)
        # A deny the surface takes away frees what it denied to every agent using it.
        _assert_surfaces_may_be_binned(_ceiling_for_request(self.request), [instance])
        super().perform_destroy(instance)

    def get_serializer_class(self):
        if self.action in ("list", "retrieve"):
            return SurfaceReadSerializer
        if self.action == "partial_update":
            return SurfacePatchWriteSerializer
        return SurfaceWriteSerializer

    def get_serializer_context(self):
        context = super().get_serializer_context()
        context["org_id"] = self.get_active_org_id()
        return context

    @extend_schema(request=SurfaceWriteSerializer, responses=SurfaceReadSerializer)
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        lock_org_checked_saves(self.get_active_org_id())
        ctx = self.get_serializer_context()
        # The `owner_agent` field answers a hidden agent like a missing one and needs
        # Edit on a new owner.
        write_serializer = SurfaceWriteSerializer(data=request.data, context=ctx)
        write_serializer.is_valid(raise_exception=True)
        self.perform_create(write_serializer)
        instance = write_serializer.instance
        instance.refresh_from_db()

        return Response(
            SurfaceReadSerializer(instance, context=ctx).data,
            status=status.HTTP_201_CREATED,
        )

    @extend_schema(request=SurfacePatchWriteSerializer, responses=SurfaceReadSerializer)
    @transaction.atomic
    def partial_update(self, request, *args, **kwargs):
        instance = self.get_object()
        # Locked and re-read before it is validated or checked: the secret Use and file
        # access checks judge the surface as the last save of it left it.
        lock_org_checked_saves(instance.org_id)
        instance.refresh_from_db(
            from_queryset=Surface.all_objects.select_for_update(no_key=True, of=("self",))
        )
        ctx = self.get_serializer_context()
        ctx["partial"] = True

        write_serializer = SurfacePatchWriteSerializer(
            instance, data=request.data, partial=True, context=ctx
        )
        write_serializer.is_valid(raise_exception=True)
        self.run_secret_use_check(instance, write_serializer.validated_data)
        # What the surface gives a node listing it is locked by that node's file access.
        with NodeRunInputLock(_ceiling_for_request(request)).guarding_surface(
            write_serializer, instance
        ):
            instance = write_serializer.save()
        instance.refresh_from_db()

        return Response(
            SurfaceReadSerializer(instance, context=ctx).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        request=SurfaceCombineRequestSerializer,
        responses={
            200: OpenApiResponse(
                response=SurfaceReadSerializer,
                description="Combined surface data merged from the requested surfaces.",
            ),
            400: OpenApiResponse(description="Invalid surface ids or conflicting RAG configs."),
        },
    )
    @action(detail=False, methods=["post"], url_path="combine")
    @reads_only
    def combine(self, request):
        ctx = self.get_serializer_context()
        request_serializer = SurfaceCombineRequestSerializer(data=request.data, context=ctx)
        request_serializer.is_valid(raise_exception=True)

        validated_ids = {s.pk for s in request_serializer.validated_data["surface_ids"]}
        surfaces_qs = self.get_queryset().filter(id__in=validated_ids)
        # Only ids and modes are combined: the payload is rendered without names or
        # authorship, which no one reads here.
        surface_dicts = SurfaceReadSerializer(
            surfaces_qs, many=True, context={**ctx, RENDER_FOR_NO_PERSON_CONTEXT_KEY: True}
        ).data

        combined = SurfaceCombineService.combine(surface_dicts)
        _show_only_viewable_files(
            combined["storage_items"], EntityPermissionResolver.for_request(request)
        )
        return Response(combined, status=status.HTTP_200_OK)

    @extend_schema(
        responses={
            200: OpenApiResponse(
                response=SurfaceUsageSerializer,
                description="Agents defaulting to this surface and flow nodes attaching it.",
            ),
        },
    )
    @action(detail=True, methods=["get"], url_path="usage")
    @reads_only
    def usage(self, request, pk=None):
        surface = self.get_object()
        return Response(
            SurfaceUsageService.usage(surface=surface, entity_permissions=self._owner_resolver())
        )
