"""The plugin run guard: a run that uses anything a non-active grant owns is refused before it starts."""

import pytest
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from plugins.exceptions import PluginSuspendedError
from plugins.models import GrantState, Plugin, PluginOwnedResource
from plugins.ownership.owned_resource_summary import owned_resource_summary
from plugins.runs import run_guard
from plugins.runs.owned_resource_index import BlockingOwner, OwnedResourceIndex
from plugins.runs.run_guard import PluginRunGuard
from tables.models import Session
from tables.services.run_admission import RunKind, RunSubject, assert_run_admitted
from tables.services.run_resources import RunResources

from tests.plugins_tests.suspension_helpers import REACHES, flow, orphan, own, set_state

pytestmark = [pytest.mark.django_db]


@pytest.fixture
def weather(running_plugin):
    return running_plugin()


@pytest.fixture
def grant(weather, grant_to, acme):
    """Weather in Acme, suspended."""
    return set_state(grant_to(weather, acme), GrantState.SUSPENDED)


@pytest.fixture
def olga(client_as, admin_acme, acme):
    client = client_as(admin_acme)
    client.credentials(HTTP_X_ORGANIZATION_ID=str(acme.pk))
    return client


def _run(client, graph):
    return client.post(reverse("run-session"), {"graph_id": graph.pk, "variables": {}}, format="json")


def _flow_subject(graph):
    return RunSubject(RunKind.FLOW, graph.pk, graph.org_id)


# ---- what a run reaches ----


@pytest.mark.parametrize("reach", REACHES.values(), ids=REACHES.keys())
def test_an_organization_flow_using_a_suspended_plugin_s_row_is_refused_before_anything_is_written(
    reach, grant, acme, olga, redis_client_mock
):
    reached = reach(acme)
    own(reached.row, grant)
    # Building some rows publishes on their own (a trigger node's trigger configs).
    redis_client_mock.reset_mock()

    response = _run(olga, reached.flow)

    assert response.status_code == 409, response.content
    assert response.json()["errors"][0]["code"] == "plugin_suspended"
    assert not Session.objects.exists()
    redis_client_mock.publish.assert_not_called()


@pytest.mark.parametrize("reach", REACHES.values(), ids=REACHES.keys())
def test_the_same_flow_is_admitted_while_the_grant_is_active(
    reach, grant, acme, running_plugin, grant_to, monkeypatch
):
    reached = reach(acme)
    own(reached.row, grant)
    set_state(grant, GrantState.ACTIVE)
    # Another plugin suspended in Acme, owning something this flow never reaches, so the
    # guard walks the run instead of taking the fast path.
    almanac_grant = set_state(grant_to(running_plugin(id="almanac", name="Almanac"), acme), GrantState.SUSPENDED)
    own(flow(acme, "Almanac"), almanac_grant)
    walked = []
    collect = run_guard.RunResourceCollector.collect
    monkeypatch.setattr(
        run_guard.RunResourceCollector, "collect", lambda self, subject: walked.append(subject) or collect(self, subject)
    )

    assert_run_admitted(_flow_subject(reached.flow))
    assert walked == [_flow_subject(reached.flow)]


def test_a_flow_using_nothing_the_plugin_owns_runs_while_it_is_suspended(
    grant, acme, olga, org_storage, redis_client_mock
):
    org_storage(acme)
    own(flow(acme, "Weather forecast"), grant)
    plain = flow(acme, "Plain")

    response = _run(olga, plain)

    assert response.status_code == 201, response.content
    assert Session.objects.filter(graph=plain).count() == 1


@pytest.mark.parametrize("state", [GrantState.GRANTING, GrantState.INSTALL_FAILED, GrantState.SUSPENDED])
def test_every_non_active_state_refuses(grant, acme, state):
    forecast = flow(acme, "Weather forecast")
    own(forecast, grant)
    set_state(grant, state)

    with pytest.raises(PluginSuspendedError):
        PluginRunGuard().check(_flow_subject(forecast))


def test_a_row_whose_grant_is_gone_refuses(weather, acme):
    forecast = flow(acme, "Weather forecast")
    orphan(forecast, acme)

    with pytest.raises(PluginSuspendedError) as refused:
        PluginRunGuard().check(_flow_subject(forecast))

    assert refused.value.context["plugin"] == {"identifier": "weather", "name": "Weather"}


def test_once_the_plugin_row_is_gone_its_identifier_names_it(weather, grant_to, acme):
    forecast = flow(acme, "Weather forecast")
    own(forecast, grant_to(weather, acme))
    Plugin.objects.filter(pk=weather.pk).delete()

    with pytest.raises(PluginSuspendedError) as refused:
        PluginRunGuard().check(_flow_subject(forecast))

    assert refused.value.context["plugin"] == {"identifier": "weather", "name": "weather"}


# ---- organizations ----


def test_a_suspension_in_another_organization_never_refuses_this_one(weather, grant_to, acme, beta):
    beta_grant = set_state(grant_to(weather, beta), GrantState.SUSPENDED)
    beta_flow = flow(beta, "Weather forecast")
    own(beta_flow, beta_grant)
    acme_flow = flow(acme, "Weather forecast")

    assert_run_admitted(_flow_subject(acme_flow))
    with pytest.raises(PluginSuspendedError):
        assert_run_admitted(_flow_subject(beta_flow))


# ---- the answer ----


def test_the_refusal_names_the_plugin_and_the_organization_never_the_resource(grant, acme, olga, redis_client_mock):
    reached = REACHES["secret declared by python code"](acme)
    reached.row.name = "very-private-secret-name"
    reached.row.save(update_fields=["name"])
    own(reached.row, grant)

    response = _run(olga, reached.flow)
    body = response.json()

    assert response.status_code == 409, body
    assert body["type"] == "client_error"
    assert [{key: value for key, value in item.items() if key != "detail"} for item in body["errors"]] == [
        {
            "code": "plugin_suspended",
            "attr": None,
            "context": {"plugin": {"identifier": "weather", "name": "Weather"}, "organization": {"id": acme.pk}},
        }
    ]
    assert "very-private-secret-name" not in str(body)
    assert str(reached.row.pk) not in str(body).replace(str(acme.pk), "")


# ---- independence ----


def test_the_guard_refuses_with_the_plugin_platform_off(grant, acme, olga, settings, redis_client_mock):
    settings.PLUGINS_ENABLED = False
    forecast = flow(acme, "Weather forecast")
    own(forecast, grant)

    assert _run(olga, forecast).status_code == 409
    assert not Session.objects.exists()


# ---- the index of owned rows ----


def _owner(identifier, grant_id=1):
    return BlockingOwner(
        plugin_identifier=identifier, plugin_name=identifier, grant_id=grant_id, grant_state="suspended", since=None
    )


def _uses(*prefixes):
    return RunResources(refs=frozenset(), storage_prefixes=frozenset(prefixes))


def test_a_file_is_found_under_each_folder_a_run_reaches_and_nowhere_else():
    weather_owner, alerts_owner = _owner("weather"), _owner("alerts", 2)
    index = OwnedResourceIndex(
        {},
        [("b/4.txt", weather_owner), ("a/b/2.txt", alerts_owner), ("ab/3.txt", weather_owner), ("a/1.txt", weather_owner)],
    )

    assert index.first_owner(_uses("a/")) == alerts_owner
    assert index.first_owner(_uses("a/b/")) == alerts_owner
    assert index.first_owner(_uses("ab/")) == weather_owner
    assert index.first_owner(_uses("b/", "c/")) == weather_owner
    assert index.first_owner(_uses("c/")) is None
    assert index.first_owner(_uses("a/c/")) is None


def test_rows_of_a_model_gone_from_the_code_are_skipped(weather, grant_to, acme):
    grant = set_state(grant_to(weather, acme), GrantState.SUSPENDED)
    forecast = flow(acme, "Weather forecast")
    own(forecast, grant)
    gone = ContentType.objects.create(app_label="tables", model="removedmodel")
    PluginOwnedResource.objects.create(
        org=acme, grant=grant, plugin_identifier="weather", content_type=gone, object_id=forecast.pk
    )

    index = OwnedResourceIndex.for_grant(grant)

    assert index.holds("tables.Graph", forecast.pk)
    assert owned_resource_summary(grant) == [{"model": "tables.Graph", "label": "Flows", "count": 1}]
