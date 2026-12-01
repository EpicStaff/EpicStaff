from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from tables.serializers.dashboard_serializers import (
    DashboardReportSerializer,
    DashboardStatsQuerySerializer,
)
from tables.swagger_schemas.common_schemas import UNAUTHORIZED_401_RESPONSE

DASHBOARD_REPORT_GET = {
    "summary": "Get the dashboard summary",
    "description": (
        "Returns the prepared dashboard summary of the active organization: resource "
        "totals, active triggers, live sessions and knowledge indexing usage."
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

DASHBOARD_STATS_GET = {
    "summary": "Get dashboard statistics for a period",
    "description": (
        "Finished sessions of the active organization from 'from' to 'to' (UTC). "
        "'run_type' keeps all sessions, only live ones, or only test runs started from a "
        "trigger node. 'periods': sessions by status and tokens for each day, month or year; "
        "periods without sessions have zeros. 'flows': runs, success rate (% ended), average "
        "and p95 duration in seconds, and tokens per flow; p95 is the upper bound of the "
        "duration group it falls in. 'triggers': sessions per trigger type. 'sources': "
        "sessions and tokens per starter (user, API key, plugin, or trigger type). "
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
                        "flows": [
                            {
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
                        ],
                        "triggers": [{"trigger_type": "webhook", "sessions": 15}],
                        "sources": [
                            {
                                "source_kind": "trigger",
                                "source_ref": "webhook",
                                "source_name": "webhook",
                                "sessions": 15,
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
                    },
                    response_only=True,
                ),
            ],
        ),
        400: OpenApiResponse(
            response=OpenApiTypes.OBJECT,
            description="'from', 'to', 'group' or 'run_type' is invalid.",
        ),
        401: UNAUTHORIZED_401_RESPONSE,
        403: DASHBOARD_REPORT_GET["responses"][403],
    },
}
