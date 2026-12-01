from __future__ import annotations

from django.db import transaction
from django.db.models import Q
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rbac.access.action_map import DEFAULT_ACTION_MAP
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import HasOrgPermission
from rbac.authorship import authorship_prefetches
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedViewSetMixin
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.views.recycle_bin_mixins import RECYCLE_BIN_ACTION_MAP, RecycleBinActionsMixin
from user_audit.read_only import reads_only

from agents.models.surface_models import Surface
from agents.serializers.surface_serializers import (
    SurfaceCombineRequestSerializer,
    SurfacePatchWriteSerializer,
    SurfaceReadSerializer,
    SurfaceUsageSerializer,
    SurfaceWriteSerializer,
)
from agents.services.surface_combine_service import SurfaceCombineService
from agents.services.surface_usage_service import SurfaceUsageService

_AGENT = kind_for("agent")


class SurfaceViewSet(OrgScopedViewSetMixin, RecycleBinActionsMixin, viewsets.ModelViewSet):
    """Surfaces of the active organization.

    Every action passes the resource-type check on surfaces. A surface owned by an
    agent also follows that agent: reading it needs View on the agent, any write Edit,
    and a surface of an agent the caller cannot view is not found. Giving a surface an
    owner agent, or another one, needs Edit on that agent. A shared surface (no owner
    agent) is decided by the resource-type check alone.

    The per-agent rule lives here and not in `EntityPermissionQuerysetMixin`: that
    mixin's child views always have a parent, and a shared surface has none.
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
    http_method_names = ["get", "post", "patch", "delete", "head", "options"]
    queryset = Surface.objects.select_related(
        "org",
        "owner_agent",
    ).prefetch_related(
        *authorship_prefetches(),
        "python_tools__python_tool",
        "mcp_tools__mcp_tool",
        "storage_items__storage_file",
        "knowledge__collection",
        "knowledge__naive_search_config",
        "knowledge__graph_basic_search_config",
        "knowledge__graph_local_search_config",
        "knowledge__graph_global_search_config",
        "knowledge__graph_drift_search_config",
    )

    def get_queryset(self):
        queryset = super().get_queryset().filter(self._shared_or_of_viewable_agent())
        if self.action == "usage":
            # Usage reads only the surface and its owner; the detail prefetches would be wasted queries.
            return queryset.prefetch_related(None)
        return queryset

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

    def check_object_permissions(self, request, obj):
        super().check_object_permissions(request, obj)
        if obj.owner_agent_id is not None:
            read_only = self.rbac_action_map.get(self.action) == Permission.READ
            self._assert_on_owner_agent(
                obj.owner_agent_id, Permission.READ if read_only else Permission.UPDATE
            )

    @extend_schema(request=SurfaceWriteSerializer, responses=SurfaceReadSerializer)
    @transaction.atomic
    def create(self, request, *args, **kwargs):
        ctx = self.get_serializer_context()
        write_serializer = self._write_serializer(
            SurfaceWriteSerializer, data=request.data, context=ctx
        )
        write_serializer.is_valid(raise_exception=True)
        self._assert_may_be_owned_by(write_serializer)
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
        ctx = self.get_serializer_context()
        ctx["partial"] = True

        write_serializer = self._write_serializer(
            SurfacePatchWriteSerializer, instance, data=request.data, partial=True, context=ctx
        )
        write_serializer.is_valid(raise_exception=True)
        self._assert_may_be_owned_by(write_serializer)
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
        # A surface of an agent the caller cannot view is refused like a missing id.
        surface_ids = request_serializer.fields["surface_ids"].child_relation
        surface_ids.queryset = surface_ids.queryset.filter(self._shared_or_of_viewable_agent())
        request_serializer.is_valid(raise_exception=True)

        validated_ids = {s.pk for s in request_serializer.validated_data["surface_ids"]}
        surfaces_qs = self.get_queryset().filter(id__in=validated_ids)
        surface_dicts = [
            SurfaceReadSerializer(surface, context=ctx).data for surface in surfaces_qs
        ]

        combined = SurfaceCombineService.combine(surface_dicts)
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
            SurfaceUsageService.usage(
                surface=surface, entity_permissions=self._entity_permissions()
            )
        )

    def _entity_permissions(self) -> EntityPermissionResolver:
        return EntityPermissionResolver.for_request(self.request)

    def _viewable_agents(self):
        return self._entity_permissions().accessible(_AGENT)

    def _shared_or_of_viewable_agent(self) -> Q:
        return Q(owner_agent__isnull=True) | Q(owner_agent__in=self._viewable_agents().values("pk"))

    def _write_serializer(self, serializer_class, *args, **kwargs):
        """Build a write serializer whose `owner_agent` accepts only agents the caller may view.

        An agent the caller cannot view is then refused by the field itself, in the
        field's words for an id that does not exist.
        """
        serializer = serializer_class(*args, **kwargs)
        owner_agent = serializer.fields["owner_agent"]
        owner_agent.queryset = owner_agent.queryset.filter(
            pk__in=self._viewable_agents().values("pk")
        )
        return serializer

    def _assert_may_be_owned_by(self, write_serializer) -> None:
        """Require Edit on the agent a write makes the owner of the surface."""
        owner_agent = write_serializer.validated_data.get("owner_agent")
        if owner_agent is not None:
            self._assert_on_owner_agent(owner_agent.pk, Permission.UPDATE)

    def _assert_on_owner_agent(self, agent_id: int, action: Permission) -> None:
        self._entity_permissions().assert_can(_AGENT, [agent_id], action, not_found=NotFound())
