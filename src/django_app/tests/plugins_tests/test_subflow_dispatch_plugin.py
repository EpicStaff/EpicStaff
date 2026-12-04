"""A subflow a plugin's session dispatches is checked by the plugin's run rules, as if the plugin
had started it itself: the plugin must still be able to call EpicStaff in the organization, may
still run flows there, and the run guard sees the plugin as the run's principal."""

import pytest
from django.utils import timezone
from plugins.models import GrantState, PluginGrant, PluginPackage, PluginServiceAccount
from plugins.ownership.request_scope import current_scope, request_scope
from rbac.models import OrganizationUser
from tables.models import Edge, EndNode, Graph, Session, StartNode, SubGraphNode
from tables.models.graph_models import ClassificationDecisionTableNode
from tables.models.session_models import SessionPrincipal, SessionTrigger
from tables.services import plugin_run_scope
from tables.services.session_manager_service import SessionManagerService
from tables.services.subflow_dispatch_service import SubflowDispatchService
from tables.services.trigger_spec import TriggerSpec

from tests.plugins_tests.package_builder import sample_manifest
from tests.plugins_tests.suspension_helpers import llm_config, marker, orphan, own, secret_row, set_state

pytestmark = [pytest.mark.django_db]

PLUGIN_CANNOT_START_FLOWS = "plugin can no longer start flows"
RUN_REFUSED = "subflow run was refused"
FLOWS_USE = {"resource_type": "flows", "actions": ["read", "use"], "reason": "Runs the forecast flow."}
FLOWS_READ_ONLY = {"resource_type": "flows", "actions": ["read"], "reason": "Reads the forecast flow."}
SECRETS = {"resource_type": "secrets", "actions": ["read", "create", "use"], "reason": "Stores its gateway key."}


@pytest.fixture
def received_by_crew(monkeypatch):
    """Session data published to crew, which one crew instance receives."""
    published = []
    monkeypatch.setattr(
        SessionManagerService().redis_service,
        "publish_session_data",
        lambda *, session_data, **kwargs: published.append(session_data) or 1,
    )
    return published


@pytest.fixture
def weather_access():
    return [FLOWS_USE, SECRETS]


@pytest.fixture
def weather(weather_backend, service_account_key, acme, weather_access):
    """Weather running with a backend and a key-holding service account in Acme."""
    plugin = weather_backend(access=weather_access)
    service_account_key(plugin, acme)
    return plugin


@pytest.fixture
def grant(weather, acme):
    return PluginGrant.objects.get(plugin=weather, org=acme)


def _flow(organization, name: str) -> Graph:
    """A flow that runs without storage: a start node connected to an end node."""
    graph = Graph.objects.create(name=name, org=organization)
    start = StartNode.objects.create(graph=graph, variables={})
    end = EndNode.objects.create(graph=graph, output_map={})
    Edge.objects.create(graph=graph, start_node_id=start.pk, end_node_id=end.pk)
    return graph


@pytest.fixture
def parent_flow(acme):
    return _flow(acme, "Forecast")


@pytest.fixture
def child_flow(acme):
    return _flow(acme, "Notify subscribers")


def _parent_session(graph, **principal_fields) -> Session:
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.RUN)
    SessionTrigger.objects.create(session=session, **TriggerSpec.manual().to_fields())
    SessionPrincipal.objects.create(session=session, **principal_fields)
    return session


def _started_by_weather(graph, person=None) -> Session:
    return _parent_session(
        graph,
        kind=SessionPrincipal.ActionKind.PLUGIN,
        plugin_identifier="weather",
        user=person,
        email=person.email if person is not None else None,
    )


def _dispatch(parent: Session, child_flow):
    node = SubGraphNode.objects.create(
        graph=parent.graph, subgraph=child_flow, node_name="notify", separate_session=True
    )
    return SubflowDispatchService().dispatch(parent.pk, node.pk, {})


def _children_of(parent: Session):
    return Session.objects.filter(trigger__triggered_by_session=parent)


def _flow_with_header_marker(organization, headers):
    graph = _flow(organization, "Classify alerts")
    config = llm_config(organization, "Alert classifier", extra_headers=headers)
    ClassificationDecisionTableNode.objects.create(graph=graph, node_name="cdt", default_llm_config=config)
    return graph


def _refused_child(acme):
    return _flow_with_header_marker(acme, marker(secret_row(acme, "ACME_KEY")))


@pytest.mark.parametrize("for_a_person", [True, False], ids=["for_a_person", "on_its_own"])
def test_the_child_of_a_plugin_s_session_runs_as_the_plugin(
    weather, parent_flow, child_flow, member_only, received_by_crew, for_a_person
):
    person = member_only if for_a_person else None
    parent = _started_by_weather(parent_flow, person)

    result = _dispatch(parent, child_flow)

    assert (result.started, result.error) == (True, None)
    principal = Session.objects.get(pk=result.session_id).principal
    assert (principal.kind, principal.plugin_identifier, principal.api_key_id) == (
        SessionPrincipal.ActionKind.PLUGIN,
        "weather",
        None,
    )
    assert (principal.user, principal.email) == ((person, person.email) if person else (None, None))
    assert [data.id for data in received_by_crew] == [result.session_id]


def _suspend_grant(grant, settings, person):
    set_state(grant, GrantState.SUSPENDED)


def _revoke_service_account(grant, settings, person):
    PluginServiceAccount.objects.filter(grant=grant).update(revoked_at=timezone.now())


def _remove_grant(grant, settings, person):
    PluginGrant.objects.filter(pk=grant.pk).delete()


def _deactivate_organization(grant, settings, person):
    grant.org.is_active = False
    grant.org.save(update_fields=["is_active"])


def _turn_platform_off(grant, settings, person):
    settings.PLUGINS_ENABLED = False


def _move_to_a_package_without_backend(grant, settings, person):
    # A frontend-only version: the service account keeps its keys, but nothing could call
    # with them any more (and such a manifest cannot declare access).
    plugin = grant.plugin
    PluginPackage.objects.filter(pk=plugin.current_package_id).update(
        manifest=sample_manifest(version=plugin.current_package.version)
    )


def _person_leaves_the_organization(grant, settings, person):
    OrganizationUser.objects.filter(user=person, org=grant.org).delete()


@pytest.mark.parametrize(
    "take_away",
    [
        _suspend_grant,
        _revoke_service_account,
        _remove_grant,
        _deactivate_organization,
        _turn_platform_off,
        _move_to_a_package_without_backend,
        _person_leaves_the_organization,
    ],
)
def test_a_plugin_that_can_no_longer_call_dispatches_nothing(
    grant, member_only, parent_flow, child_flow, received_by_crew, settings, take_away
):
    parent = _started_by_weather(parent_flow, member_only)
    take_away(grant, settings, member_only)

    result = _dispatch(parent, child_flow)

    assert (result.started, result.session_id, result.error) == (False, None, PLUGIN_CANNOT_START_FLOWS)
    assert not _children_of(parent).exists()
    assert received_by_crew == []


@pytest.mark.parametrize("weather_access", [[FLOWS_READ_ONLY, SECRETS]], ids=["flows_read_only"])
def test_a_plugin_that_may_no_longer_run_flows_dispatches_nothing(weather, parent_flow, child_flow, received_by_crew):
    parent = _started_by_weather(parent_flow)

    result = _dispatch(parent, child_flow)

    assert (result.started, result.session_id, result.error) == (False, None, PLUGIN_CANNOT_START_FLOWS)
    assert not _children_of(parent).exists()
    assert received_by_crew == []


def test_without_the_plugins_app_a_plugin_s_session_dispatches_nothing(
    weather, parent_flow, child_flow, received_by_crew, monkeypatch
):
    monkeypatch.setattr(plugin_run_scope, "_registered_scope", None)
    parent = _started_by_weather(parent_flow)

    result = _dispatch(parent, child_flow)

    assert (result.started, result.session_id, result.error) == (False, None, PLUGIN_CANNOT_START_FLOWS)
    assert not _children_of(parent).exists()
    assert received_by_crew == []


def _flow_owned_by_a_plugin_without_a_grant(acme, child_flow):
    orphan(child_flow, acme, identifier="maps")
    return child_flow


def _flow_naming_a_secret_the_plugin_may_not_reference(acme, child_flow):
    return _refused_child(acme)


@pytest.mark.parametrize(
    "refused_child",
    [_flow_owned_by_a_plugin_without_a_grant, _flow_naming_a_secret_the_plugin_may_not_reference],
)
def test_the_run_guard_refuses_a_child_the_plugin_may_not_start(
    weather, acme, parent_flow, child_flow, received_by_crew, refused_child
):
    refused_flow = refused_child(acme, child_flow)
    parent = _started_by_weather(parent_flow)

    result = _dispatch(parent, refused_flow)

    assert (result.started, result.session_id, result.error) == (False, None, RUN_REFUSED)
    assert not _children_of(parent).exists()
    assert received_by_crew == []


def test_a_child_naming_the_plugin_s_own_secret_starts(weather, grant, acme, parent_flow, received_by_crew):
    own_key = secret_row(acme, "Weather gateway key")
    own(own_key, grant)
    child_flow = _flow_with_header_marker(acme, marker(own_key))
    parent = _started_by_weather(parent_flow)

    result = _dispatch(parent, child_flow)

    assert (result.started, result.error) == (True, None)
    assert [data.id for data in received_by_crew] == [result.session_id]


def test_a_person_s_session_may_dispatch_a_child_naming_the_person_s_secret(
    acme, admin_acme, parent_flow, received_by_crew
):
    child_flow = _flow_with_header_marker(acme, marker(secret_row(acme, "ACME_KEY")))
    parent = _parent_session(
        parent_flow, kind=SessionPrincipal.ActionKind.USER, user=admin_acme, email=admin_acme.email
    )

    result = _dispatch(parent, child_flow)

    assert (result.started, result.error) == (True, None)


@pytest.mark.parametrize("refused", [False, True], ids=["started", "refused"])
def test_dispatch_inside_a_request_leaves_the_request_s_scope_as_it_was(
    weather, acme, parent_flow, child_flow, received_by_crew, refused
):
    parent = _started_by_weather(parent_flow)

    with request_scope() as outer:
        result = _dispatch(parent, _refused_child(acme) if refused else child_flow)

        assert result.started is not refused
        assert current_scope() is outer
        assert (outer.principal, outer.created) == (None, [])


@pytest.fixture
def system_client(api_client, env_api_key):
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key)
    return api_client


def test_the_endpoint_answers_a_plugin_refusal_as_a_refused_run(
    grant, parent_flow, child_flow, received_by_crew, system_client
):
    parent = _started_by_weather(parent_flow)
    set_state(grant, GrantState.SUSPENDED)
    node = SubGraphNode.objects.create(graph=parent_flow, subgraph=child_flow, node_name="notify", separate_session=True)

    response = system_client.post(
        f"/api/internal/sessions/{parent.pk}/subflow-dispatch/", {"node_id": node.pk, "input": {}}, format="json"
    )

    assert response.status_code == 503, response.content
    assert response.json() == {"started": False, "session_id": None, "error": PLUGIN_CANNOT_START_FLOWS}
