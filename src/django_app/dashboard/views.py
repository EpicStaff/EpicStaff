from django.db.models import Q
from drf_spectacular.utils import extend_schema
from rbac.access.gates import HasOrgPermission
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from utils.pagination import DefaultLimitOffsetPagination

from dashboard.models import DashboardActiveTrigger, DashboardReport
from dashboard.serializers import (
    ACTIVE_TRIGGER_ORDER,
    DashboardActiveTriggerSerializer,
    DashboardActiveTriggersQuerySerializer,
    DashboardFlowsQuerySerializer,
    DashboardReportSerializer,
    DashboardSourcesQuerySerializer,
    DashboardStatsQuerySerializer,
)
from dashboard.services.report import live_sessions
from dashboard.services.stats import (
    flow_rows,
    flow_stats,
    flow_summary,
    flow_totals,
    period_stats,
    source_filter,
    source_rows,
    source_totals,
    trigger_stats,
)
from dashboard.swagger_schemas import (
    DASHBOARD_ACTIVE_TRIGGERS_GET,
    DASHBOARD_FLOWS_GET,
    DASHBOARD_LIVE_GET,
    DASHBOARD_REPORT_GET,
    DASHBOARD_SOURCES_GET,
    DASHBOARD_STATS_GET,
)


class DashboardViewSet(OrgScopedResolverMixin, viewsets.ViewSet):
    authentication_classes = [JwtAuthentication, ApiKeyAuthentication]
    permission_classes = [IsAuthenticated, HasOrgPermission]
    rbac_resource_type = ResourceType.DASHBOARD
    rbac_action_map = {"list": Permission.READ}


class DashboardReportView(DashboardViewSet):
    @extend_schema(**DASHBOARD_REPORT_GET)
    def list(self, request):
        report = DashboardReport.objects.filter(org_id=self.get_active_org_id()).first()
        if report is None:
            return Response({"code": "report_not_ready"}, status=status.HTTP_404_NOT_FOUND)
        return Response(DashboardReportSerializer(report).data)


class DashboardLiveView(DashboardViewSet):
    @extend_schema(**DASHBOARD_LIVE_GET)
    def list(self, request):
        return Response(live_sessions(self.get_active_org_id()))


class DashboardStatsView(DashboardViewSet):
    @extend_schema(**DASHBOARD_STATS_GET)
    def list(self, request):
        query = DashboardStatsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        scope = (self.get_active_org_id(), data["from"], data["to"])
        run_type = data["run_type"]
        return Response(
            {
                "periods": period_stats(*scope, data["group"], run_type),
                "flows": flow_stats(*scope, run_type),
                **flow_summary(*scope, run_type),
                "triggers": trigger_stats(*scope, run_type),
            }
        )


class DashboardFlowsView(DashboardViewSet):
    pagination_class = DefaultLimitOffsetPagination

    @extend_schema(**DASHBOARD_FLOWS_GET)
    def list(self, request):
        query = DashboardFlowsQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        scope = (self.get_active_org_id(), data["from"], data["to"], data["run_type"])
        source = Q()
        if data.get("source_kind"):
            source = source_filter(data["source_kind"], data["source_ref"])
        flows = flow_totals(*scope, source)
        all_flows = list(flows.order_by("graph_name", "graph_id"))
        if data.get("graph_id"):
            flows = flows.filter(graph_id__in=data["graph_id"])
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            flows.order_by(data["ordering"], "graph_name", "graph_id"), request, self
        )
        response = paginator.get_paginated_response(flow_rows(page, *scope, source))
        response.data["flows"] = [
            {"graph_id": flow["graph_id"], "graph_name": flow["graph_name"]} for flow in all_flows
        ]
        response.data["max_avg_seconds"] = max(
            (flow["avg_seconds"] for flow in all_flows), default=0
        )
        return response


class DashboardSourcesView(DashboardViewSet):
    pagination_class = DefaultLimitOffsetPagination

    @extend_schema(**DASHBOARD_SOURCES_GET)
    def list(self, request):
        query = DashboardSourcesQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        data = query.validated_data
        sources = source_totals(
            self.get_active_org_id(), data["from"], data["to"], data["run_type"]
        )
        if data.get("source_kind"):
            sources = sources.filter(source_kind__in=data["source_kind"])
        if data.get("graph_id"):
            sources = sources.filter(graph_id__in=data["graph_id"])
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(
            sources.order_by(data["ordering"], "-sessions", "source_kind", "ref"), request, self
        )
        return paginator.get_paginated_response(source_rows(page))


class DashboardActiveTriggersView(DashboardViewSet):
    pagination_class = DefaultLimitOffsetPagination

    @extend_schema(**DASHBOARD_ACTIVE_TRIGGERS_GET)
    def list(self, request):
        query = DashboardActiveTriggersQuerySerializer(data=request.query_params)
        query.is_valid(raise_exception=True)
        filters = query.validated_data
        triggers = DashboardActiveTrigger.objects.filter(org_id=self.get_active_org_id())
        flows = list(
            triggers.values("graph_id", "graph_name").distinct().order_by("graph_name", "graph_id")
        )
        if filters.get("trigger_type"):
            triggers = triggers.filter(trigger_type__in=filters["trigger_type"])
        if filters.get("graph_id"):
            triggers = triggers.filter(graph_id__in=filters["graph_id"])
        paginator = self.pagination_class()
        page = paginator.paginate_queryset(triggers.order_by(*ACTIVE_TRIGGER_ORDER), request, self)
        response = paginator.get_paginated_response(
            DashboardActiveTriggerSerializer(page, many=True).data
        )
        response.data["flows"] = flows
        return response
