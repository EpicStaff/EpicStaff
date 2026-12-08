"""GET/PATCH /api/organizations/spend/ — the active organisation's spend limits per period,
with the live spend from the Redis ledger and the state of each period. The organisation
comes only from the X-Organization-Id header, as the frontend sends it on non-admin URLs."""

from datetime import UTC, datetime
from decimal import Decimal
from unittest.mock import patch

import fakeredis
import pytest
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APIClient

from rbac.models import OrganizationConfig
from tables.services.redis_service import RedisService
from tests.error_envelope import error_codes
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

URL = "/api/organizations/spend/"
# A Wednesday: its week started on Monday 2026-12-07.
NOW = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)
NO_LIMITS = {"day": None, "week": None, "month": None, "year": None}


@pytest.fixture
def spend_server():
    return fakeredis.FakeServer()


@pytest.fixture
def spend_redis(spend_server):
    # The client Django uses everywhere: RedisService's, without decoded responses.
    redis = fakeredis.FakeRedis(server=spend_server)
    with patch.object(RedisService(), "_redis_client", redis):
        yield redis


@pytest.fixture
def fixed_now(monkeypatch):
    monkeypatch.setattr(timezone, "now", lambda: NOW)


@pytest.fixture
def admin_client(client_as, admin_acme, acme):
    # Only the header names the organisation: no query parameter, no body field.
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))
    return client


def _set_limits(client, limits: dict):
    response = client.patch(URL, {"limits": limits}, format="json")
    assert response.status_code == status.HTTP_200_OK, response.content
    return response


def _redis_limits(redis, org) -> dict:
    stored = redis.hgetall(f"org:{org.id}:spend:limits")
    return {field.decode(): Decimal(value.decode()) for field, value in stored.items()}


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("spent", "spent_usd", "used_fraction", "state"),
    [
        pytest.param(None, "0.000000", 0.0, "ok", id="nothing-spent"),
        pytest.param("39.99", "39.990000", 0.7998, "ok", id="under-80-percent"),
        pytest.param("40.00", "40.000000", 0.8, "warning", id="at-80-percent"),
        pytest.param("50.00", "50.000000", 1.0, "reached", id="at-the-limit"),
    ],
)
def test_get_shows_the_live_spend_and_state_of_a_limited_period(
    admin_client, acme, spend_redis, fixed_now, spent, spent_usd, used_fraction, state
):
    _set_limits(admin_client, {"day": "50.00"})
    if spent is not None:
        spend_redis.set(f"org:{acme.id}:spend:day:2026-12-09", spent)

    response = admin_client.get(URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    day = response.json()["periods"][0]
    assert day == {
        "period": "day",
        "starts_at": "2026-12-09T00:00:00Z",
        "resets_at": "2026-12-10T00:00:00Z",
        "spent_usd": spent_usd,
        "limit_usd": "50.00",
        "used_fraction": used_fraction,
        "state": state,
    }


@pytest.mark.django_db
def test_get_lists_day_week_month_and_year_with_their_bounds(admin_client, acme, spend_redis, fixed_now):
    _set_limits(admin_client, {"day": "50.00"})
    spend_redis.set(f"org:{acme.id}:spend:week:2026-W50", "12.5")

    response = admin_client.get(URL)

    assert response.status_code == status.HTTP_200_OK, response.content
    body = response.json()
    assert body["limits"] == {**NO_LIMITS, "day": "50.00"}
    assert [
        (period["period"], period["starts_at"], period["resets_at"], period["spent_usd"])
        for period in body["periods"]
    ] == [
        ("day", "2026-12-09T00:00:00Z", "2026-12-10T00:00:00Z", "0.000000"),
        ("week", "2026-12-07T00:00:00Z", "2026-12-14T00:00:00Z", "12.500000"),
        ("month", "2026-12-01T00:00:00Z", "2027-01-01T00:00:00Z", "0.000000"),
        ("year", "2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z", "0.000000"),
    ]
    # A period without a limit has no fraction and the state "none".
    week = body["periods"][1]
    assert (week["limit_usd"], week["used_fraction"], week["state"]) == (None, None, "none")


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change", "expected_limits"),
    [
        pytest.param(
            {"day": "50.00"}, {**NO_LIMITS, "day": "50.00", "month": "500.00"}, id="sets-one-keeps-the-rest"
        ),
        pytest.param({"month": None}, NO_LIMITS, id="null-removes-a-limit"),
        pytest.param({}, {**NO_LIMITS, "month": "500.00"}, id="empty-changes-nothing"),
        pytest.param({"week": 25}, {**NO_LIMITS, "week": "25.00", "month": "500.00"}, id="json-number"),
    ],
)
def test_patch_changes_only_the_periods_it_names_and_syncs_them_to_redis(
    admin_client, acme, spend_redis, fixed_now, change, expected_limits
):
    _set_limits(admin_client, {"month": "500.00"})

    response = admin_client.patch(URL, {"limits": change}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.json()["limits"] == expected_limits
    assert admin_client.get(URL).json()["limits"] == expected_limits
    assert _redis_limits(spend_redis, acme) == {
        period: Decimal(limit) for period, limit in expected_limits.items() if limit is not None
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("body", "attr"),
    [
        pytest.param({"limits": {"day": 0}}, "limits.day", id="zero"),
        pytest.param({"limits": {"day": -1}}, "limits.day", id="negative"),
        pytest.param({"limits": {"day": "1000000000.00"}}, "limits.day", id="above-the-maximum"),
        pytest.param({"limits": {"week": "50.005"}}, "limits.week", id="three-decimal-places"),
        pytest.param({"limits": {"day": ""}}, "limits.day", id="empty-string"),
        pytest.param({"limits": {"day": "abc"}}, "limits.day", id="not-a-number"),
        pytest.param({"limits": {"hour": "5"}}, "limits.hour", id="unknown-period"),
        pytest.param({"day": "50.00"}, "limits", id="without-limits"),
    ],
)
def test_patch_rejects_an_invalid_limit_under_its_field(admin_client, acme, spend_redis, body, attr):
    response = admin_client.patch(URL, body, format="json")

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    body = response.json()
    # The page shows each error under the field its dotted `attr` names.
    assert body["type"] == "client_error"
    assert [item["attr"] for item in body["errors"]] == [attr]
    assert _redis_limits(spend_redis, acme) == {}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send",
    [
        pytest.param(lambda client: client.get(URL), id="get"),
        pytest.param(lambda client: client.patch(URL, {"limits": {"day": "1.00"}}, format="json"), id="patch"),
    ],
)
def test_member_without_organizations_update_is_refused(client_as, member_only, acme, spend_redis, send):
    client = client_as(member_only)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = send(client)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert _redis_limits(spend_redis, acme) == {}


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send",
    [
        pytest.param(lambda client: client.get(URL), id="get"),
        pytest.param(lambda client: client.patch(URL, {"limits": {"day": "1.00"}}, format="json"), id="patch"),
    ],
)
def test_admin_of_another_organisation_gets_404(client_as, admin_acme, beta, spend_redis, send):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(beta.id))

    response = send(client)

    assert response.status_code == status.HTTP_404_NOT_FOUND, response.content
    assert _redis_limits(spend_redis, beta) == {}


@pytest.mark.django_db
def test_get_answers_503_when_redis_is_unreachable(admin_client, spend_server, spend_redis):
    spend_server.connected = False

    response = admin_client.get(URL)

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE, response.content
    assert error_codes(response.json()) == ["spend_unavailable"]


@pytest.mark.django_db
def test_patch_answers_503_and_keeps_the_saved_limits_when_redis_is_unreachable(
    admin_client, acme, spend_server, spend_redis
):
    _set_limits(admin_client, {"month": "500.00"})
    spend_server.connected = False

    response = admin_client.patch(URL, {"limits": {"day": "50.00", "month": None}}, format="json")

    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE, response.content
    assert error_codes(response.json()) == ["spend_unavailable"]
    # Postgres and Redis must not disagree: the limits the ledger enforces stay the saved ones.
    assert OrganizationConfig.objects.get(org=acme).spend_limits() == {
        **NO_LIMITS,
        "month": Decimal("500.00"),
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    "send",
    [
        pytest.param(lambda client: client.get(URL), id="get"),
        pytest.param(lambda client: client.patch(URL, {"limits": {"day": "1.00"}}, format="json"), id="patch"),
    ],
)
def test_api_key_is_refused_even_for_an_organisation_admin(issue_api_key, admin_acme, acme, spend_redis, send):
    raw_key, _ = issue_api_key(user=admin_acme, org=acme)
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.id))

    response = send(client)

    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    assert _redis_limits(spend_redis, acme) == {}
