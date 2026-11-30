from drf_spectacular.utils import extend_schema
from rbac.access.gates import HasOrgPermission
from rbac.identity.authentication import ApiKeyAuthentication, JwtAuthentication
from rbac.models.enums import Permission, ResourceType
from rbac.scoping.mixins import OrgScopedResolverMixin
from rest_framework import status, viewsets
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from tables.models import DashboardReport
from tables.serializers.dashboard_serializers import (
    DashboardReportSerializer,
    DashboardStatsQuerySerializer,
)
from tables.services.dashboard.stats import (
    flow_stats,
    period_stats,
    source_stats,
    trigger_stats,
)
from tables.swagger_schemas.dashboard_schemas import DASHBOARD_REPORT_GET, DASHBOARD_STATS_GET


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
                "triggers": trigger_stats(*scope, run_type),
                "sources": source_stats(*scope, run_type),
            }
        )
