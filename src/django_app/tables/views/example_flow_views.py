from drf_spectacular.utils import OpenApiParameter, OpenApiResponse, extend_schema
from rbac.access.gates import HasOrgPermission
from rbac.access.resolver import resolve_request_permissions
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.serializers.example_flow_serializers import (
    ExampleFlowDetailSerializer,
    ExampleFlowLabelSerializer,
    ExampleFlowSerializer,
    ExampleSaveOptionsSerializer,
    SavedExampleSerializer,
    SaveExampleAsFlowSerializer,
)
from tables.services.example_flows import usable_choices
from tables.services.example_flows.catalog import Example, get_example_catalog
from tables.services.example_flows.save_as_flow_service import save_example_as_flow

_SLUG_PARAMETER = OpenApiParameter("slug", str, OpenApiParameter.PATH)


class ExampleFlowViewSet(OrgScopedResolverMixin, viewsets.ViewSet):
    """The read-only example flows, and saving one as a flow of the active organization.

    Examples come from files in the project (`get_example_catalog`), not from the database,
    so there is no queryset to scope; every AI model, collection and label a save names is
    resolved inside the active organization by the service.
    """

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS
    rbac_action_map = {
        "list": Permission.READ,
        "retrieve": Permission.READ,
        "save_options": Permission.CREATE,
        "save_as_flow": Permission.CREATE,
    }
    lookup_field = "slug"

    @extend_schema(responses=ExampleFlowSerializer(many=True))
    def list(self, request):
        return Response(ExampleFlowSerializer(get_example_catalog().examples, many=True).data)

    @extend_schema(
        parameters=[_SLUG_PARAMETER],
        responses={200: ExampleFlowDetailSerializer, 404: OpenApiResponse()},
    )
    def retrieve(self, request, slug=None):
        return Response(ExampleFlowDetailSerializer(_get_example(slug)).data)

    @extend_schema(
        parameters=[_SLUG_PARAMETER],
        responses={
            200: ExampleSaveOptionsSerializer,
            403: OpenApiResponse(),
            404: OpenApiResponse(),
        },
        description=(
            "The choices the save accepts: usable AI models, the usable default of each role "
            "and the completed indexes for each knowledge slot. Needs `llm_configs: read`, "
            "and `knowledge_sources: read` when the example has knowledge slots."
        ),
    )
    @action(detail=True, methods=["get"], url_path="save-options")
    def save_options(self, request, slug=None):
        permissions = resolve_request_permissions(request)
        if not permissions.can(ResourceType.LLM_CONFIGS, Permission.READ):
            raise PermissionDenied("You do not have permission to read llm_configs.")
        example = _get_example(slug)
        if example.requirements.knowledge_slots and not permissions.can(
            ResourceType.KNOWLEDGE_SOURCES, Permission.READ
        ):
            raise PermissionDenied("You do not have permission to read knowledge_sources.")
        options = usable_choices.save_options(example, self.get_active_org_id())
        return Response(ExampleSaveOptionsSerializer(options).data)

    @extend_schema(
        parameters=[_SLUG_PARAMETER],
        request=SaveExampleAsFlowSerializer,
        responses={
            201: SavedExampleSerializer,
            400: OpenApiResponse(),
            403: OpenApiResponse(),
            404: OpenApiResponse(),
        },
        description=(
            "Import a copy of the example into the active organization, bound to the chosen "
            "AI models and indexes. Nothing is written on any failure."
        ),
    )
    @action(detail=True, methods=["post"], url_path="save-as-flow")
    def save_as_flow(self, request, slug=None):
        example = _get_example(slug)
        serializer = SaveExampleAsFlowSerializer(data=request.data, context={"example": example})
        serializer.is_valid(raise_exception=True)
        saved = save_example_as_flow(
            example,
            serializer.validated_data,
            org_id=self.get_active_org_id(),
            user=request.user,
            effective_permissions=resolve_request_permissions(request),
        )
        return Response(SavedExampleSerializer(saved).data, status=status.HTTP_201_CREATED)


class ExampleFlowLabelViewSet(viewsets.ViewSet):
    """The example catalog's own labels; read-only, never copied into an organization."""

    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.FLOWS

    @extend_schema(responses=ExampleFlowLabelSerializer(many=True))
    def list(self, request):
        return Response(ExampleFlowLabelSerializer(get_example_catalog().labels, many=True).data)


def _get_example(slug: str) -> Example:
    example = get_example_catalog().get(slug)
    if example is None:
        raise NotFound("No example with this slug.")
    return example
