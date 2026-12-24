from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.gates import HasOrgPermission
from rbac.models.enums import ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import viewsets
from rest_framework.permissions import IsAuthenticated
from utils.pagination import DefaultLimitOffsetPagination

from tools.models import PythonCodeTool
from tools.serializers.tool_list_serializers import (
    ToolListItemSerializer,
    ToolListQuerySerializer,
)
from tools.services.tool_list_service import ToolListQueryService, ToolSortOrder


class ToolListPagination(DefaultLimitOffsetPagination):
    """Pages of 50 by default; the response also carries the list's two unfiltered flags."""

    default_limit = 50

    def get_paginated_response_schema(self, schema):
        paginated = super().get_paginated_response_schema(schema)
        paginated["properties"]["has_tools"] = {
            "type": "boolean",
            "description": "The reader may view any tool at all, filters aside.",
        }
        paginated["properties"]["has_exportable_tools"] = {
            "type": "boolean",
            "description": "The reader may view a custom Python or MCP tool of the org, filters aside.",
        }
        paginated["required"] += ["has_tools", "has_exportable_tools"]
        return paginated


def _list_parameter(name: str, description: str) -> OpenApiParameter:
    return OpenApiParameter(name, OpenApiTypes.STR, OpenApiParameter.QUERY, description=description)


class ToolListViewSet(OrgScopedResolverMixin, viewsets.ViewSet):
    """GET /api/tool-list/: the active org's Python and MCP tools as one slim, paged list.

    Read-only. Scoped by `ToolListQueryService`: built-in Python tools for every org,
    custom Python and MCP tools of the active org only, and of those the ones the caller
    may View by its role and per-item rules.
    """

    # Names the served model for user-action records (`model_of`); never queried.
    queryset = PythonCodeTool.objects.none()
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.TOOLS
    pagination_class = ToolListPagination

    @extend_schema(
        summary="Slim paged list of Python and MCP tools",
        description=(
            "One list of the tools of the active organization the caller may view, both kinds "
            "sorted and paged together. Rows hold no code, libraries or MCP connection settings; "
            "each carries the caller's permissions on it and why the caller may not copy it. Usage "
            "counts only the surfaces of agents and flows the caller may view. "
            "`has_tools` and `has_exportable_tools` ignore every filter. A label id that is "
            "not a tool label of the active organization or a built-in one is a 400."
        ),
        parameters=[
            _list_parameter("search", "Case-insensitive match on the tool name."),
            _list_parameter("type", "Comma-separated: custom, built-in, mcp. Any of them."),
            _list_parameter(
                "usage",
                "Comma-separated: agent_surface, shared_surface, inline_surface (any of "
                "them), or unused alone.",
            ),
            _list_parameter(
                "labels",
                "Comma-separated label ids. A tool needs each of them, or one of its "
                "descendants. Built-in labels count.",
            ),
            OpenApiParameter(
                "unlabeled",
                OpenApiTypes.BOOL,
                OpenApiParameter.QUERY,
                description="Only tools with no label of the org and no built-in label. Not with labels.",
            ),
            OpenApiParameter(
                "sort",
                OpenApiTypes.STR,
                OpenApiParameter.QUERY,
                enum=ToolSortOrder.values,
                description="Ties go custom, built-in, MCP, then by id.",
            ),
        ],
        responses={200: ToolListItemSerializer(many=True)},
    )
    def list(self, request):
        query_serializer = ToolListQuerySerializer(data=request.query_params)
        query_serializer.is_valid(raise_exception=True)
        service = ToolListQueryService(
            self.get_active_org_id(), EntityPermissionResolver.for_request(request)
        )

        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            service.rows(query_serializer.to_query()), request, view=self
        )
        items = ToolListItemSerializer(service.to_items(page), many=True).data
        response = paginator.get_paginated_response(items)
        response.data.update(service.flags())
        return response
