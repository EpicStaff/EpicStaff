from django.urls import path

from dashboard.views import (
    DashboardActiveTriggersView,
    DashboardFlowsView,
    DashboardLiveView,
    DashboardReportView,
    DashboardSourcesView,
    DashboardStatsView,
)

urlpatterns = [
    path(
        "report/",
        DashboardReportView.as_view({"get": "list"}),
        name="dashboard-report",
    ),
    path(
        "stats/",
        DashboardStatsView.as_view({"get": "list"}),
        name="dashboard-stats",
    ),
    path(
        "live/",
        DashboardLiveView.as_view({"get": "list"}),
        name="dashboard-live",
    ),
    path(
        "active-triggers/",
        DashboardActiveTriggersView.as_view({"get": "list"}),
        name="dashboard-active-triggers",
    ),
    path(
        "flows/",
        DashboardFlowsView.as_view({"get": "list"}),
        name="dashboard-flows",
    ),
    path(
        "sources/",
        DashboardSourcesView.as_view({"get": "list"}),
        name="dashboard-sources",
    ),
]
