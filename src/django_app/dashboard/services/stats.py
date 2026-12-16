from collections.abc import Iterator
from datetime import date, timedelta

from django.db.models import (
    Case,
    Count,
    F,
    FloatField,
    OuterRef,
    Q,
    QuerySet,
    Subquery,
    Sum,
    Value,
    When,
)
from django.db.models.functions import Cast, Coalesce, TruncMonth, TruncYear
from tables.models import Session
from tables.models.session_models import SessionPrincipal

from dashboard.models import (
    DURATION_BUCKET_COUNT,
    DURATION_BUCKET_UPPER_SECONDS,
    DashboardSessionDailyStat,
)
from dashboard.services.rollup import FINAL_STATUSES

PERIOD_GROUPS = {"day": F("day"), "month": TruncMonth("day"), "year": TruncYear("day")}

RUN_TYPE_FILTERS = {"all": {}, "live": {"is_test": False}, "test": {"is_test": True}}

MAX_PERIODS = 1000

FLOWS_PREVIEW = 8
FLOW_ORDERINGS = ("runs", "success_rate", "avg_seconds", "total", "cost_usd")
SOURCE_ORDERINGS = ("sessions", "total", "cost_usd")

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


def source_filter(source_kind: str, source_ref: str) -> Q:
    if source_kind == SessionPrincipal.ActionKind.TRIGGER:
        return Q(source_kind=source_kind, trigger_type=source_ref)
    return Q(source_kind=source_kind, source_ref=source_ref)


def flow_totals(
    org_id: int, first: date, last: date, run_type: str = "all", source: Q = Q()
) -> QuerySet:
    rows = _rows(org_id, first, last, run_type).filter(source)
    latest_name = rows.filter(graph_id=OuterRef("graph_id")).order_by("-day").values("graph_name")
    completed = Coalesce(Sum("session_count", filter=Q(status=Session.SessionStatus.END)), 0)
    return (
        rows.values("graph_id")
        .annotate(
            graph_name=Subquery(latest_name[:1]),
            runs=Sum("session_count"),
            success_rate=Cast(completed * 100.0 / Sum("session_count"), FloatField()),
            avg_seconds=Cast(
                Sum("duration_seconds_sum") * 1.0 / Sum("session_count"), FloatField()
            ),
            **TOKEN_SUMS,
        )
        .filter(runs__gt=0)
    )


def flow_rows(
    flows: list[dict],
    org_id: int,
    first: date,
    last: date,
    run_type: str = "all",
    source: Q = Q(),
) -> list[dict]:
    histograms = {flow["graph_id"]: [0] * DURATION_BUCKET_COUNT for flow in flows}
    rows = _rows(org_id, first, last, run_type).filter(source, graph_id__in=histograms)
    for row in rows.values("graph_id", "duration_histogram"):
        histogram = histograms[row["graph_id"]]
        histograms[row["graph_id"]] = [
            total + count for total, count in zip(histogram, row["duration_histogram"], strict=True)
        ]
    return [
        {
            "graph_id": flow["graph_id"],
            "graph_name": flow["graph_name"],
            "runs": flow["runs"],
            "success_rate": round(flow["success_rate"], 1),
            "avg_seconds": round(flow["avg_seconds"], 1),
            "p95_seconds": _percentile_seconds(histograms[flow["graph_id"]], 0.95),
            "tokens": _tokens_response({key: flow[key] for key in TOKEN_SUMS}),
        }
        for flow in flows
    ]


def flow_stats(org_id: int, first: date, last: date, run_type: str = "all") -> list[dict]:
    flows = flow_totals(org_id, first, last, run_type).order_by("-runs", "graph_name", "graph_id")
    return flow_rows(list(flows[:FLOWS_PREVIEW]), org_id, first, last, run_type)


def flow_summary(org_id: int, first: date, last: date, run_type: str = "all") -> dict:
    totals = _rows(org_id, first, last, run_type).aggregate(
        runs=Sum("session_count"),
        seconds=Sum("duration_seconds_sum"),
        flows=Count("graph_id", distinct=True),
    )
    runs = totals["runs"] or 0
    return {
        "flow_count": totals["flows"],
        "avg_seconds": round(totals["seconds"] / runs, 1) if runs else 0,
    }


def trigger_stats(org_id: int, first: date, last: date, run_type: str = "all") -> list[dict]:
    rows = (
        _rows(org_id, first, last, run_type)
        .values("trigger_type")
        .annotate(sessions=Sum("session_count"))
        .order_by("-sessions", "trigger_type")
    )
    return [{"trigger_type": row["trigger_type"], "sessions": row["sessions"]} for row in rows]


def source_totals(org_id: int, first: date, last: date, run_type: str = "all") -> QuerySet:
    is_trigger = Q(source_kind=SessionPrincipal.ActionKind.TRIGGER)
    rows = _rows(org_id, first, last, run_type).annotate(
        ref=Case(When(is_trigger, then=F("trigger_type")), default=F("source_ref"))
    )
    latest_name = (
        rows.filter(source_kind=OuterRef("source_kind"), ref=OuterRef("ref"))
        .exclude(source_name="")
        .order_by("-day")
        .values("source_name")
    )
    return rows.values("source_kind", "ref").annotate(
        name=Case(
            When(is_trigger, then=F("ref")),
            default=Coalesce(Subquery(latest_name[:1]), Value("")),
        ),
        sessions=Sum("session_count"),
        **TOKEN_SUMS,
    )


def source_rows(sources: list[dict]) -> list[dict]:
    return [
        {
            "source_kind": source["source_kind"],
            "source_ref": source["ref"],
            "source_name": source["name"],
            "sessions": source["sessions"],
            "tokens": _tokens_response({key: source[key] for key in TOKEN_SUMS}),
        }
        for source in sources
    ]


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


def period_count(first: date, last: date, group: str) -> int:
    """Number of calendar periods of `group` that the range first..last touches."""
    if group == "day":
        return (last - first).days + 1
    if group == "month":
        return (last.year - first.year) * 12 + last.month - first.month + 1
    return last.year - first.year + 1


def _period_starts(first: date, last: date, group: str) -> Iterator[date]:
    # Each start is derived from its index: stepping from one start to the next would
    # compute a date after the last period, which overflows past date.max.
    for index in range(period_count(first, last, group)):
        if group == "day":
            yield first + timedelta(days=index)
        elif group == "month":
            year, month_index = divmod(first.year * 12 + first.month - 1 + index, 12)
            yield date(year, month_index + 1, 1)
        else:
            yield date(first.year + index, 1, 1)
