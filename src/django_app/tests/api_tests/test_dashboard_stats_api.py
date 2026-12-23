from datetime import date
from decimal import Decimal

import pytest
from django.urls import reverse
from rest_framework import status
from dashboard.models import DURATION_BUCKET_COUNT, DashboardSessionDailyStat
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

pytestmark = pytest.mark.django_db

URL = reverse("dashboard-stats")


def _get(client, org, **params):
    return client.get(URL, params, HTTP_X_ORGANIZATION_ID=str(org.id))


def _get_sources(client, org, **params):
    return client.get(
        reverse("dashboard-sources"), {**NOVEMBER, **params}, HTTP_X_ORGANIZATION_ID=str(org.id)
    )


def _stat(org, day, status, sessions, source_ref="1", **fields):
    DashboardSessionDailyStat.objects.create(
        **{
            "org": org,
            "day": day,
            "graph_id": 1,
            "graph_name": "Orders",
            "status": status,
            "trigger_type": "manual",
            "source_kind": "user",
            "source_ref": source_ref,
            "session_count": sessions,
            "duration_histogram": [0] * DURATION_BUCKET_COUNT,
            **fields,
        }
    )


def _histogram(**counts_by_bucket):
    histogram = [0] * DURATION_BUCKET_COUNT
    for bucket, count in counts_by_bucket.items():
        histogram[int(bucket.removeprefix("b"))] = count
    return histogram


NOVEMBER = {"from": "2026-11-01", "to": "2026-11-30", "group": "month"}


def test_months_are_summed_and_empty_months_are_zero(client_as, admin_acme, acme):
    _stat(acme, date(2026, 10, 5), "end", 3, total_tokens=100, cost_usd=Decimal("0.5"))
    _stat(acme, date(2026, 10, 9), "end", 2, total_tokens=50, cost_usd=Decimal("0.25"))
    _stat(acme, date(2026, 11, 20), "error", 1)

    response = _get(client_as(admin_acme), acme, **{"from": "2026-09-15", "to": "2026-11-23"}, group="month")

    assert response.status_code == status.HTTP_200_OK
    periods = response.data["periods"]
    assert [p["period"] for p in periods] == ["2026-09-01", "2026-10-01", "2026-11-01"]
    assert periods[0]["by_status"] == {"end": 0, "error": 0, "stop": 0, "expired": 0}
    assert periods[1]["by_status"]["end"] == 5
    assert periods[1]["tokens"]["total"] == 150
    assert Decimal(periods[1]["tokens"]["cost_usd"]) == Decimal("0.75")
    assert periods[2]["by_status"]["error"] == 1


def test_days_sum_rows_of_own_org_only(client_as, admin_acme, acme, beta):
    _stat(acme, date(2026, 11, 22), "end", 2, source_ref="1")
    _stat(acme, date(2026, 11, 22), "end", 3, source_ref="2")
    _stat(beta, date(2026, 11, 22), "end", 7)

    response = _get(client_as(admin_acme), acme, **{"from": "2026-11-22", "to": "2026-11-23"}, group="day")

    assert [p["by_status"]["end"] for p in response.data["periods"]] == [5, 0]


@pytest.mark.parametrize(
    "params",
    [
        {"from": "2026-11-23", "to": "2026-11-01", "group": "day"},
        {"from": "2026-11-01", "to": "2026-11-23", "group": "week"},
        {"from": "2026-11-01", "to": "2026-11-23", "group": "day", "run_type": "demo"},
    ],
)
def test_invalid_query_is_400(client_as, admin_acme, acme, params):
    assert _get(client_as(admin_acme), acme, **params).status_code == status.HTTP_400_BAD_REQUEST


def test_member_without_dashboard_read_is_refused(client_as, member_only, acme):
    response = _get(client_as(member_only), acme, **{"from": "2026-11-01", "to": "2026-11-23"}, group="day")

    assert response.status_code == status.HTTP_403_FORBIDDEN


@pytest.mark.parametrize(("run_type", "expected"), [("all", 5), ("live", 3), ("test", 2)])
def test_run_type_filters_every_block(client_as, admin_acme, acme, run_type, expected):
    _stat(acme, date(2026, 11, 5), "end", 3, is_test=False)
    _stat(acme, date(2026, 11, 5), "end", 2, is_test=True, source_ref="2")

    data = _get(client_as(admin_acme), acme, **NOVEMBER, run_type=run_type).data

    assert data["periods"][0]["by_status"]["end"] == expected
    assert data["flows"][0]["runs"] == expected
    assert data["triggers"] == [{"trigger_type": "manual", "sessions": expected}]
    sources = _get_sources(client_as(admin_acme), acme, run_type=run_type).data["results"]
    assert sum(source["sessions"] for source in sources) == expected


def test_flows_report_runs_success_average_p95_and_tokens(client_as, admin_acme, acme):
    _stat(
        acme,
        date(2026, 11, 3),
        "end",
        3,
        graph_name="Orders (old name)",
        duration_seconds_sum=30,
        duration_histogram=_histogram(b2=3),
        total_tokens=100,
    )
    _stat(
        acme,
        date(2026, 11, 9),
        "error",
        1,
        duration_seconds_sum=50000,
        duration_histogram=_histogram(b13=1),
        total_tokens=40,
        unknown_cost_count=1,
    )
    _stat(acme, date(2026, 11, 9), "end", 1, graph_id=2, graph_name="Billing")

    flows = _get(client_as(admin_acme), acme, **NOVEMBER).data["flows"]

    assert [flow["graph_name"] for flow in flows] == ["Orders", "Billing"]
    orders = flows[0]
    assert orders["runs"] == 4
    assert orders["success_rate"] == 75.0
    assert orders["avg_seconds"] == 12507.5
    assert orders["p95_seconds"] == 86400
    assert orders["tokens"]["total"] == 140
    assert orders["tokens"]["unknown_cost_count"] == 1


@pytest.mark.parametrize(
    ("histogram", "expected"),
    [(_histogram(b0=10), 1), (_histogram(b2=19, b9=1), 15), (_histogram(b14=4), 86400)],
)
def test_p95_is_the_upper_bound_of_its_duration_group(
    client_as, admin_acme, acme, histogram, expected
):
    _stat(acme, date(2026, 11, 3), "end", sum(histogram), duration_histogram=histogram)

    flows = _get(client_as(admin_acme), acme, **NOVEMBER).data["flows"]

    assert flows[0]["p95_seconds"] == expected


def test_triggers_are_counted_and_sorted_by_sessions(client_as, admin_acme, acme):
    _stat(acme, date(2026, 11, 3), "end", 2)
    _stat(acme, date(2026, 11, 3), "end", 5, trigger_type="webhook", source_kind="trigger")
    _stat(acme, date(2026, 11, 4), "error", 1, trigger_type="webhook", source_kind="trigger")

    triggers = _get(client_as(admin_acme), acme, **NOVEMBER).data["triggers"]

    assert triggers == [
        {"trigger_type": "webhook", "sessions": 6},
        {"trigger_type": "manual", "sessions": 2},
    ]


def test_sources_merge_one_starter_and_group_triggers_by_type(client_as, admin_acme, acme):
    _stat(acme, date(2026, 11, 3), "end", 1, source_name="old@acme.test", total_tokens=10)
    _stat(acme, date(2026, 11, 8), "error", 2, source_name="new@acme.test", total_tokens=20)
    trigger = {"source_kind": "trigger", "source_ref": ""}
    _stat(acme, date(2026, 11, 3), "end", 4, trigger_type="webhook", total_tokens=500, **trigger)
    _stat(acme, date(2026, 11, 3), "end", 1, trigger_type="schedule", total_tokens=70, **trigger)
    _stat(
        acme,
        date(2026, 11, 3),
        "end",
        1,
        source_kind="plugin",
        source_ref="slack-bot",
        source_name="slack-bot",
        total_tokens=5,
        cost_usd=Decimal("0.25"),
    )

    sources = _get_sources(client_as(admin_acme), acme).data["results"]

    assert [(s["source_kind"], s["source_ref"], s["source_name"]) for s in sources] == [
        ("trigger", "webhook", "webhook"),
        ("trigger", "schedule", "schedule"),
        ("user", "1", "new@acme.test"),
        ("plugin", "slack-bot", "slack-bot"),
    ]
    assert sources[2]["sessions"] == 3
    assert sources[2]["tokens"]["total"] == 30
    assert Decimal(sources[3]["tokens"]["cost_usd"]) == Decimal("0.25")


def test_unknown_cost_is_counted_in_periods_flows_and_sources(client_as, admin_acme, acme):
    _stat(acme, date(2026, 11, 3), "end", 3, total_tokens=90, unknown_cost_count=2)
    _stat(acme, date(2026, 11, 4), "end", 1, total_tokens=10, unknown_cost_count=1)

    data = _get(client_as(admin_acme), acme, **NOVEMBER).data

    assert data["periods"][0]["tokens"]["unknown_cost_count"] == 3
    assert data["flows"][0]["tokens"]["unknown_cost_count"] == 3
    sources = _get_sources(client_as(admin_acme), acme).data["results"]
    assert sources[0]["tokens"]["unknown_cost_count"] == 3


def test_empty_range_returns_zero_periods_and_empty_lists(client_as, admin_acme, acme):
    data = _get(client_as(admin_acme), acme, **NOVEMBER).data

    assert data["periods"][0]["tokens"]["unknown_cost_count"] == 0
    assert data["flows"] == []
    assert data["triggers"] == []


FLOWS_URL = reverse("dashboard-flows")


def _get_flows(client, org, **params):
    return client.get(FLOWS_URL, {**NOVEMBER, **params}, HTTP_X_ORGANIZATION_ID=str(org.id))


def _flows(org, count):
    for graph_id in range(1, count + 1):
        _stat(
            org,
            date(2026, 11, 3),
            "end",
            graph_id,
            graph_id=graph_id,
            graph_name=f"Flow {graph_id:02}",
            duration_seconds_sum=graph_id * graph_id * 10,
        )


def test_stats_keep_top_flows_and_summarize_all(client_as, admin_acme, acme):
    _flows(acme, 10)

    data = _get(client_as(admin_acme), acme, **NOVEMBER).data

    assert [flow["graph_id"] for flow in data["flows"]] == [10, 9, 8, 7, 6, 5, 4, 3]
    assert data["flow_count"] == 10
    assert data["avg_seconds"] == 70.0


def test_flows_page_sorted_by_ordering(client_as, admin_acme, acme):
    _flows(acme, 5)
    _stat(acme, date(2026, 11, 4), "error", 5, graph_id=1, graph_name="Flow 01")

    response = _get_flows(client_as(admin_acme), acme, ordering="success_rate", limit=2)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["count"] == 5
    assert [flow["graph_id"] for flow in response.data["results"]] == [1, 2]
    assert response.data["results"][0]["success_rate"] == 16.7
    assert response.data["next"]


def test_flows_filter_keeps_full_flow_list_and_scale(client_as, admin_acme, acme):
    _flows(acme, 3)

    data = _get_flows(client_as(admin_acme), acme, graph_id=[1], ordering="-avg_seconds").data

    assert [flow["graph_id"] for flow in data["results"]] == [1]
    assert [flow["graph_name"] for flow in data["flows"]] == ["Flow 01", "Flow 02", "Flow 03"]
    assert data["max_avg_seconds"] == 30.0


def test_flows_unknown_ordering_is_rejected(client_as, admin_acme, acme):
    response = _get_flows(client_as(admin_acme), acme, ordering="graph_name")

    assert response.status_code == status.HTTP_400_BAD_REQUEST


def test_flows_member_without_dashboard_read_is_refused(client_as, member_only, acme):
    response = _get_flows(client_as(member_only), acme)

    assert response.status_code == status.HTTP_403_FORBIDDEN


def test_sources_sorted_by_cost_and_filtered_by_kind(client_as, admin_acme, acme):
    _stat(acme, date(2026, 11, 3), "end", 1, source_ref="1", cost_usd=Decimal("0.5"))
    _stat(acme, date(2026, 11, 3), "end", 1, source_ref="2", cost_usd=Decimal("2"))
    _stat(acme, date(2026, 11, 3), "end", 1, source_kind="plugin", source_ref="bot")
    client = client_as(admin_acme)

    by_cost = _get_sources(client, acme, ordering="-cost_usd", limit=2).data
    users = _get_sources(client, acme, source_kind="user").data

    assert by_cost["count"] == 3
    assert [source["source_ref"] for source in by_cost["results"]] == ["2", "1"]
    assert {source["source_ref"] for source in users["results"]} == {"1", "2"}


def test_flows_sorted_by_tokens(client_as, admin_acme, acme):
    _stat(acme, date(2026, 11, 3), "end", 5, graph_id=1, total_tokens=10)
    _stat(acme, date(2026, 11, 3), "end", 1, graph_id=2, graph_name="Billing", total_tokens=900)

    flows = _get_flows(client_as(admin_acme), acme, ordering="-total").data["results"]

    assert [flow["graph_id"] for flow in flows] == [2, 1]


def _starters_of_two_flows(org):
    webhook = {"source_kind": "trigger", "source_ref": "", "trigger_type": "webhook"}
    _stat(org, date(2026, 11, 3), "end", 4, graph_id=1, total_tokens=40, **webhook)
    _stat(org, date(2026, 11, 3), "end", 2, graph_id=2, graph_name="Billing", total_tokens=20, **webhook)
    _stat(org, date(2026, 11, 3), "end", 3, graph_id=1, source_ref="7", total_tokens=30)
    _stat(org, date(2026, 11, 3), "end", 1, graph_id=2, graph_name="Billing", source_ref="8")


def test_flows_of_one_trigger_type(client_as, admin_acme, acme):
    _starters_of_two_flows(acme)

    data = _get_flows(
        client_as(admin_acme), acme, source_kind="trigger", source_ref="webhook"
    ).data

    assert [(flow["graph_id"], flow["runs"]) for flow in data["results"]] == [(1, 4), (2, 2)]
    assert data["results"][0]["tokens"]["total"] == 40


def test_flows_of_one_user(client_as, admin_acme, acme):
    _starters_of_two_flows(acme)

    data = _get_flows(client_as(admin_acme), acme, source_kind="user", source_ref="7").data

    assert [(flow["graph_id"], flow["runs"]) for flow in data["results"]] == [(1, 3)]
    assert [flow["graph_id"] for flow in data["flows"]] == [1]


def test_sources_of_one_flow(client_as, admin_acme, acme):
    _starters_of_two_flows(acme)

    sources = _get_sources(client_as(admin_acme), acme, graph_id=[2], ordering="-sessions").data

    assert [(s["source_ref"], s["sessions"]) for s in sources["results"]] == [
        ("webhook", 2),
        ("8", 1),
    ]


# (group, first day, last day of exactly 1000 periods, last day of 1001 periods)
PERIOD_LIMIT_RANGES = [
    ("day", "2026-01-01", "2028-09-26", "2028-09-27"),
    ("month", "2000-01-15", "2083-04-10", "2083-05-10"),
    ("year", "1000-03-01", "1999-06-01", "2000-06-01"),
]


@pytest.mark.parametrize(("group", "first", "last", "_over"), PERIOD_LIMIT_RANGES)
def test_range_of_exactly_1000_periods_is_served(client_as, admin_acme, acme, group, first, last, _over):
    response = _get(client_as(admin_acme), acme, **{"from": first, "to": last}, group=group)

    assert response.status_code == status.HTTP_200_OK
    assert len(response.data["periods"]) == 1000


@pytest.mark.parametrize(("group", "first", "_last", "over"), PERIOD_LIMIT_RANGES)
def test_range_of_1001_periods_is_400(client_as, admin_acme, acme, group, first, _last, over):
    response = _get(client_as(admin_acme), acme, **{"from": first, "to": over}, group=group)

    assert response.status_code == status.HTTP_400_BAD_REQUEST


@pytest.mark.parametrize(
    ("group", "first", "last", "count", "first_period", "last_period"),
    [
        # widest day range the page sends: 62 days
        ("day", "2026-10-15", "2026-12-15", 62, "2026-10-15", "2026-12-15"),
        # previous range of a 36-month window can touch 37 calendar months
        ("month", "2024-12-30", "2027-12-15", 37, "2024-12-01", "2027-12-01"),
    ],
)
def test_widest_dashboard_page_ranges_stay_served(
    client_as, admin_acme, acme, group, first, last, count, first_period, last_period
):
    response = _get(client_as(admin_acme), acme, **{"from": first, "to": last}, group=group)

    assert response.status_code == status.HTTP_200_OK
    periods = [p["period"] for p in response.data["periods"]]
    assert len(periods) == count
    assert (periods[0], periods[-1]) == (first_period, last_period)


@pytest.mark.parametrize(
    ("group", "first", "last_period"),
    [
        ("day", "9999-12-01", "9999-12-31"),
        ("month", "9999-10-15", "9999-12-01"),
        ("year", "9998-06-01", "9999-01-01"),
    ],
)
def test_range_ending_at_the_last_supported_day_is_served(
    client_as, admin_acme, acme, group, first, last_period
):
    response = _get(client_as(admin_acme), acme, **{"from": first, "to": "9999-12-31"}, group=group)

    assert response.status_code == status.HTTP_200_OK
    assert response.data["periods"][-1]["period"] == last_period
