from collections.abc import Iterator
from datetime import date, timedelta

from django.db.models import F, QuerySet, Sum
from django.db.models.functions import TruncMonth, TruncYear
from tables.models import DashboardSessionDailyStat, Session
from tables.models.dashboard_models import DURATION_BUCKET_COUNT, DURATION_BUCKET_UPPER_SECONDS
from tables.models.session_models import SessionPrincipal
from tables.services.dashboard.rollup import FINAL_STATUSES

PERIOD_GROUPS = {"day": F("day"), "month": TruncMonth("day"), "year": TruncYear("day")}

RUN_TYPE_FILTERS = {"all": {}, "live": {"is_test": False}, "test": {"is_test": True}}

TOKEN_FIELDS = {
    "prompt": "prompt_tokens",
    "completion": "completion_tokens",
    "cached": "cached_prompt_tokens",
    "total": "total_tokens",
    "cost_usd": "cost_usd",
    "unknown_cost_count": "unknown_cost_count",
}

TOKEN_SUMS = {key: Sum(field) for key, field in TOKEN_FIELDS.items()}


def period_stats(
    org_id: int, first: date, last: date, group: str, run_type: str = "all"
) -> list[dict]:
    periods = {
        start: {
            "by_status": dict.fromkeys(FINAL_STATUSES, 0),
            "tokens": dict.fromkeys(TOKEN_SUMS, 0),
        }
        for start in _period_starts(first, last, group)
    }
    rows = (
        _rows(org_id, first, last, run_type)
        .annotate(period=PERIOD_GROUPS[group])
        .values("period", "status")
        .annotate(sessions=Sum("session_count"), **TOKEN_SUMS)
        .order_by()
    )
    for row in rows:
        period = periods[row["period"]]
        period["by_status"][row["status"]] += row["sessions"]
        for key in TOKEN_SUMS:
            period["tokens"][key] += row[key]
    return [
        {"period": start.isoformat(), **period, "tokens": _tokens_response(period["tokens"])}
        for start, period in periods.items()
    ]


def flow_stats(org_id: int, first: date, last: date, run_type: str = "all") -> list[dict]:
    flows: dict[int, dict] = {}
    rows = (
        _rows(org_id, first, last, run_type)
        .order_by("day")
        .values(
            "graph_id",
            "graph_name",
            "status",
            "session_count",
            "duration_seconds_sum",
            "duration_histogram",
            *TOKEN_FIELDS.values(),
        )
    )
    for row in rows:
        flow = flows.setdefault(
            row["graph_id"],
            {
                "runs": 0,
                "completed": 0,
                "seconds": 0,
                "histogram": [0] * DURATION_BUCKET_COUNT,
                "tokens": dict.fromkeys(TOKEN_FIELDS, 0),
            },
        )
        flow["graph_name"] = row["graph_name"]
        flow["runs"] += row["session_count"]
        if row["status"] == Session.SessionStatus.END:
            flow["completed"] += row["session_count"]
        flow["seconds"] += row["duration_seconds_sum"]
        flow["histogram"] = [
            total + count
            for total, count in zip(flow["histogram"], row["duration_histogram"], strict=True)
        ]
        _add_tokens(flow["tokens"], row)
    result = [
        {
            "graph_id": graph_id,
            "graph_name": flow["graph_name"],
            "runs": flow["runs"],
            "success_rate": round(flow["completed"] / flow["runs"] * 100, 1),
            "avg_seconds": round(flow["seconds"] / flow["runs"], 1),
            "p95_seconds": _percentile_seconds(flow["histogram"], 0.95),
            "tokens": _tokens_response(flow["tokens"]),
        }
        for graph_id, flow in flows.items()
        if flow["runs"]
    ]
    return sorted(result, key=lambda flow: (-flow["runs"], flow["graph_name"]))


def trigger_stats(org_id: int, first: date, last: date, run_type: str = "all") -> list[dict]:
    rows = (
        _rows(org_id, first, last, run_type)
        .values("trigger_type")
        .annotate(sessions=Sum("session_count"))
        .order_by("-sessions", "trigger_type")
    )
    return [{"trigger_type": row["trigger_type"], "sessions": row["sessions"]} for row in rows]


def source_stats(org_id: int, first: date, last: date, run_type: str = "all") -> list[dict]:
    sources: dict[tuple[str, str], dict] = {}
    rows = (
        _rows(org_id, first, last, run_type)
        .order_by("day")
        .values(
            "source_kind",
            "source_ref",
            "source_name",
            "trigger_type",
            "session_count",
            *TOKEN_FIELDS.values(),
        )
    )
    for row in rows:
        is_trigger = row["source_kind"] == SessionPrincipal.ActionKind.TRIGGER
        ref = row["trigger_type"] if is_trigger else row["source_ref"]
        source = sources.setdefault(
            (row["source_kind"], ref),
            {"source_name": "", "sessions": 0, "tokens": dict.fromkeys(TOKEN_FIELDS, 0)},
        )
        source["source_name"] = (row["trigger_type"] if is_trigger else row["source_name"]) or (
            source["source_name"]
        )
        source["sessions"] += row["session_count"]
        _add_tokens(source["tokens"], row)
    result = [
        {
            "source_kind": kind,
            "source_ref": ref,
            "source_name": source["source_name"],
            "sessions": source["sessions"],
            "tokens": _tokens_response(source["tokens"]),
        }
        for (kind, ref), source in sources.items()
    ]
    return sorted(result, key=lambda source: (-source["tokens"]["total"], -source["sessions"]))


def _add_tokens(tokens: dict, row: dict) -> None:
    for key, field in TOKEN_FIELDS.items():
        tokens[key] += row[field]


def _tokens_response(tokens: dict) -> dict:
    return {**tokens, "cost_usd": str(tokens["cost_usd"])}


def _rows(org_id: int, first: date, last: date, run_type: str) -> QuerySet:
    return DashboardSessionDailyStat.objects.filter(
        org_id=org_id, day__range=(first, last), **RUN_TYPE_FILTERS[run_type]
    )


def _percentile_seconds(histogram: list[int], share: float) -> int:
    target = share * sum(histogram)
    seen = 0
    upper_bounds = (*DURATION_BUCKET_UPPER_SECONDS, DURATION_BUCKET_UPPER_SECONDS[-1])
    for upper, count in zip(upper_bounds, histogram, strict=True):
        seen += count
        if seen >= target:
            return upper
    return upper_bounds[-1]


def _period_starts(first: date, last: date, group: str) -> Iterator[date]:
    if group == "month":
        first = first.replace(day=1)
    if group == "year":
        first = first.replace(month=1, day=1)
    while first <= last:
        yield first
        if group == "day":
            first += timedelta(days=1)
        elif group == "month":
            first = (first + timedelta(days=32)).replace(day=1)
        else:
            first = first.replace(year=first.year + 1)
