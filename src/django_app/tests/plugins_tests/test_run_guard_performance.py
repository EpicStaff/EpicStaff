"""The run guard looks again just before the publish: a suspension committed while a run is
built refuses it, whether the first look walked the run or took the fast path."""

import pytest
from django.urls import reverse
from plugins.models import GrantState
from tables.models import Session
from tables.services.session_manager_service import SessionManagerService

from tests.plugins_tests.suspension_helpers import flow, own, set_state
from tests.services_tests.session_trigger_creation_test import _empty_session_data

pytestmark = [pytest.mark.django_db]


@pytest.mark.parametrize(
    "another_suspended_grant", [False, True], ids=["first look took the fast path", "first look walked the run"]
)
def test_a_suspension_committed_while_a_run_is_built_refuses_it_before_the_publish(
    running_plugin, grant_to, acme, client_as, admin_acme, redis_client_mock, monkeypatch, another_suspended_grant
):
    weather_grant = grant_to(running_plugin(), acme)
    forecast = flow(acme, "Weather forecast")
    own(forecast, weather_grant)
    if another_suspended_grant:
        # Owns a flow this run never reaches, so the first look walks the run.
        almanac_grant = set_state(
            grant_to(running_plugin(id="almanac", name="Almanac"), acme), GrantState.SUSPENDED
        )
        own(flow(acme, "Almanac"), almanac_grant)

    def suspend_while_building(session, **kwargs):
        set_state(weather_grant, GrantState.SUSPENDED)
        return _empty_session_data()

    monkeypatch.setattr(SessionManagerService(), "create_session_data", suspend_while_building)
    redis_client_mock.reset_mock()
    olga = client_as(admin_acme)
    olga.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))

    response = olga.post(reverse("run-session"), {"graph_id": forecast.pk, "variables": {}}, format="json")

    assert response.status_code == 409, response.content
    assert response.json()["errors"][0]["code"] == "plugin_suspended"
    redis_client_mock.publish.assert_not_called()
    assert list(Session.objects.filter(graph=forecast).values_list("status", flat=True)) == [
        Session.SessionStatus.STOP
    ]
