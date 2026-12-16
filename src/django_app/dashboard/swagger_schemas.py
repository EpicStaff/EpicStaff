from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

from dashboard.serializers import (
    DashboardActiveTriggersQuerySerializer,
    DashboardFlowsQuerySerializer,
    DashboardReportSerializer,
    DashboardSourcesQuerySerializer,
    DashboardStatsQuerySerializer,
)
from dashboard.services.stats import MAX_PERIODS

DASHBOARD_REPORT_GET = {
    "summary": "Get the dashboard summary",
    "description": (
        "Returns the prepared dashboard summary of the active organization: resource "
        "totals, the first 7 active triggers and their count by type, and "
        "knowledge indexing usage. All active triggers come page by page from "
        "/dashboard/active-triggers/."
    ),
    "responses": {
        200: DashboardReportSerializer,
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="The caller has no View Dashboard permission in the active organization.",
        ),
        404: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="The first summary of this organization is not built yet.",
            examples=[
                OpenApiExample(
                    "Report not ready",
                    value={"code": "report_not_ready"},
                    response_only=True,
                ),
            ],
        ),
    },
}

FLOW_EXAMPLE = {
    "graph_id": 48,
    "graph_name": "Customer support triage",
    "runs": 15,
    "success_rate": 80.0,
    "avg_seconds": 98.5,
    "p95_seconds": 900,
    "tokens": {
        "prompt": 5300,
        "completion": 1200,
        "cached": 800,
        "total": 6500,
        "cost_usd": "0.012300",
        "unknown_cost_count": 1,
    },
}

DASHBOARD_STATS_GET = {
    "summary": "Get dashboard statistics for a period",
    "description": (
        "Finished sessions of the active organization from 'from' to 'to' (UTC). The range "
        f"may have at most {MAX_PERIODS} periods of the chosen 'group'. "
        "'run_type' keeps all sessions, only live ones, or only test runs started from a "
        "trigger node. 'periods': sessions by status and tokens for each day, month or year; "
        "periods without sessions have zeros. 'flows': the 8 flows with the most runs, with "
        "runs, success rate (% ended), average and p95 duration in seconds, and tokens; p95 "
        "is the upper bound of the duration group it falls in. All flows come page by page "
        "from /dashboard/flows/. 'flow_count' and 'avg_seconds': number of flows with "
        "sessions and average duration of all sessions. 'triggers': sessions per trigger type. "
        "Token usage by starter comes page by page from /dashboard/sources/. "
        "'unknown_cost_count' counts sessions with tokens but no known price."
    ),
    "parameters": [DashboardStatsQuerySerializer],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            examples=[
                OpenApiExample(
                    "One day",
                    value={
                        "periods": [
                            {
                                "period": "2026-11-23",
                                "by_status": {"end": 12, "error": 2, "stop": 0, "expired": 1},
                                "tokens": {
                                    "prompt": 5300,
                                    "completion": 1200,
                                    "cached": 800,
                                    "total": 6500,
                                    "cost_usd": "0.012300",
                                    "unknown_cost_count": 1,
                                },
                            }
                        ],
                        "flows": [FLOW_EXAMPLE],
                        "flow_count": 1,
                        "avg_seconds": 98.5,
                        "triggers": [{"trigger_type": "webhook", "sessions": 15}],
                    },
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description=(
                "'from', 'to', 'group' or 'run_type' is invalid, or the range has more than "
                f"{MAX_PERIODS} periods of the chosen group."
            ),
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: DASHBOARD_REPORT_GET["responses"][403],
    },
}

DASHBOARD_ACTIVE_TRIGGERS_GET = {
    "summary": "List active triggers of the dashboard page by page",
    "description": (
        "Active triggers from the last prepared summary of the active organization, sorted "
        "by type, flow and node name. Repeat 'trigger_type' or 'graph_id' to filter by "
        "several values. 'flows' lists every flow that has an active trigger, so a flow "
        "filter can offer all of them."
    ),
    "parameters": [DashboardActiveTriggersQuerySerializer],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            examples=[
                OpenApiExample(
                    "First page",
                    value={
                        "count": 1,
                        "next": None,
                        "previous": None,
                        "results": [
                            {
                                "trigger_type": "schedule",
                                "node_id": 12,
                                "node_name": "Every morning",
                                "graph_id": 48,
                                "graph_name": "Weekly report digest",
                                "next_run_at": "2026-12-03T06:00:00Z",
                                "last_event_at": None,
                            }
                        ],
                        "flows": [{"graph_id": 48, "graph_name": "Weekly report digest"}],
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="The caller has no View Dashboard permission in the active organization.",
        ),
    },
}

DASHBOARD_FLOWS_GET = {
    "summary": "List flow statistics of the dashboard page by page",
    "description": (
        "Runs, success rate, average and p95 duration, and tokens of each flow with finished "
        "sessions from 'from' to 'to' (UTC). 'ordering' sorts by runs, success_rate, "
        "avg_seconds, total or cost_usd; a leading '-' sorts from high to low. Repeat 'graph_id' to show several "
        "flows. 'source_kind' with 'source_ref' counts only sessions of one starter, as /dashboard/sources/ "
        "returns it (for a trigger, 'source_ref' is the trigger type). 'flows' lists every flow of the period "
        "for a flow filter, and "
        "'max_avg_seconds' is the longest average duration among them."
    ),
    "parameters": [DashboardFlowsQuerySerializer],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            examples=[
                OpenApiExample(
                    "First page",
                    value={
                        "count": 1,
                        "next": None,
                        "previous": None,
                        "results": [FLOW_EXAMPLE],
                        "flows": [{"graph_id": 48, "graph_name": "Customer support triage"}],
                        "max_avg_seconds": 98.5,
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="The caller has no View Dashboard permission in the active organization.",
        ),
    },
}

DASHBOARD_SOURCES_GET = {
    "summary": "List token usage by starter page by page",
    "description": (
        "Sessions and tokens of each starter (user, API key, plugin, or trigger type) from "
        "'from' to 'to' (UTC). Sessions started by a trigger are grouped by trigger type. "
        "'ordering' sorts by sessions, total or cost_usd; a leading '-' sorts from high to "
        "low. Repeat 'source_kind' to show several kinds. Repeat 'graph_id' to count only "
        "sessions of these flows."
    ),
    "parameters": [DashboardSourcesQuerySerializer],
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            examples=[
                OpenApiExample(
                    "First page",
                    value={
                        "count": 1,
                        "next": None,
                        "previous": None,
                        "results": [
                            {
                                "source_kind": "trigger",
                                "source_ref": "webhook",
                                "source_name": "webhook",
                                "sessions": 15,
                                "tokens": FLOW_EXAMPLE["tokens"],
                            }
                        ],
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: DASHBOARD_REPORT_GET["responses"][403],
    },
}

DASHBOARD_LIVE_GET = {
    "summary": "Get the sessions of the dashboard that run right now",
    "description": (
        "Read from the sessions themselves on every call, not from the prepared summary. "
        "Counts root sessions of the active organization that are pending, running or "
        "waiting for a user, and lists the 7 oldest sessions waiting for a user."
    ),
    "responses": {
        200: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            examples=[
                OpenApiExample(
                    "Now",
                    value={
                        "pending": 1,
                        "running": 2,
                        "waiting_for_user": 1,
                        "waiting": [
                            {
                                "session_id": 595,
                                "graph_id": 12,
                                "graph_name": "Invoice extraction",
                                "created_at": "2026-12-03T09:12:00Z",
                            }
                        ],
                    },
                    response_only=True,
                ),
            ],
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: DASHBOARD_REPORT_GET["responses"][403],
    },
}
