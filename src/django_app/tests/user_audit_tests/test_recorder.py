import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection, transaction
from django.test import RequestFactory
from rest_framework.request import Request

from plugins.identity.principals import PluginServiceAccountPrincipal
from plugins.ownership.request_scope import request_scope
from rbac.identity.authentication import JwtOrApiKeyAuthentication
from rbac.models import OrganizationConfig
from src.shared.models import UserAction
from agents.models import AgentDefinition, Surface
from tables.models import Graph, PythonCode, PythonNode
from user_audit import recorder
from user_audit.actor import Actor, actor_from_request
from user_audit.context import user_action_context
from user_audit.recorder import record_for_user_orgs, record_user_action

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="Billing flow", org=acme)


@pytest.fixture
def python_node(flow):
    python_code = PythonCode.objects.create(code="def main():\n    return 1\n", entrypoint="main")
    return PythonNode.objects.create(
        graph=flow, python_code=python_code, node_name="Fetch invoices"
    )


def request_as(user):
    request = RequestFactory().get("/api/graphs/")
    request.user = user
    return request


def authenticated_http_request(raw_key):
    """An HttpRequest after DRF authenticated it, as the middleware's context holds it."""
    http_request = RequestFactory().get("/api/graphs/", HTTP_X_API_KEY=raw_key)
    drf_request = Request(http_request, authenticators=[JwtOrApiKeyAuthentication()])
    drf_request.user  # noqa: B018 - reading it runs authentication.
    return http_request


@pytest.mark.django_db
def test_record_sends_event_after_commit_only(
    acme, admin_acme, flow, python_node, sent_events, django_capture_on_commit_callbacks
):
    OrganizationConfig.objects.create(org=acme, retention_audit_days=90)

    with user_action_context(request_as(admin_acme)) as context:
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(
                action=UserAction.UPDATED, org_id=acme.id, target=python_node, parent=flow
            )
            assert sent_events == []

    assert context.recorded is True
    [event] = sent_events
    assert event.action == "updated"
    assert event.org_id == acme.id
    assert event.retention_days == 90
    assert (event.actor_user_id, event.actor_email, event.actor_api_key_name) == (
        admin_acme.id,
        "admin-acme-xorg@example.com",
        None,
    )
    assert (event.target_type, event.target_id, event.target_name) == (
        "python code node",
        str(python_node.id),
        "Fetch invoices",
    )
    assert (event.parent_type, event.parent_id, event.parent_name) == (
        "flow",
        str(flow.id),
        "Billing flow",
    )


@pytest.mark.django_db
@pytest.mark.parametrize("agent_specific", [True, False])
def test_record_names_a_surfaces_owner_agent_as_its_parent(
    agent_specific, acme, admin_acme, sent_events, django_capture_on_commit_callbacks
):
    agent = AgentDefinition.objects.create(org=acme, name="Researcher")
    surface = Surface.objects.create(
        org=acme, name="notes", owner_agent=agent if agent_specific else None
    )

    with user_action_context(request_as(admin_acme)):
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.UPDATED, org_id=acme.id, target=surface)

    [event] = sent_events
    expected_parent = ("agent", str(agent.id), "Researcher") if agent_specific else (None, None, None)
    assert (event.parent_type, event.parent_id, event.parent_name) == expected_parent


@pytest.mark.django_db
def test_record_is_noop_when_switch_off(
    acme, admin_acme, flow, sent_events, settings, django_capture_on_commit_callbacks
):
    settings.USER_AUDIT_TRAIL_ENABLED = False

    with user_action_context(request_as(admin_acme)) as context:
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.CREATED, org_id=acme.id, target=flow)

    assert sent_events == []
    assert context.recorded is False


@pytest.mark.django_db
def test_record_is_noop_without_context(
    acme, flow, sent_events, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        record_user_action(action=UserAction.CREATED, org_id=acme.id, target=flow)

    assert sent_events == []


@pytest.mark.django_db
def test_record_is_noop_for_anonymous_request(
    acme, flow, sent_events, django_capture_on_commit_callbacks
):
    with user_action_context(request_as(AnonymousUser())) as context:
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.CREATED, org_id=acme.id, target=flow)

    assert sent_events == []
    assert context.recorded is False


@pytest.mark.django_db
def test_record_skips_plugin_principal(
    acme, admin_acme, flow, sent_events, django_capture_on_commit_callbacks
):
    principal = PluginServiceAccountPrincipal(
        service_account_id=1,
        grant_id=1,
        pinned_org_id=acme.id,
        plugin_identifier="acme.plugin",
        plugin_name="Acme plugin",
        package=None,
        requests_per_minute=60,
        development_key=False,
        person=admin_acme,
    )
    # The session user is still on the HttpRequest; the plugin principal must win.
    with request_scope() as scope, user_action_context(request_as(admin_acme)):
        scope.principal = principal
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.CREATED, org_id=acme.id, target=flow)

    assert sent_events == []


@pytest.mark.django_db
def test_actor_for_personal_api_key_is_owner_with_key_name(regular_user, user_api_key):
    raw_key, _ = user_api_key

    actor = actor_from_request(authenticated_http_request(raw_key))

    assert actor == Actor(
        user_id=regular_user.id, email="user@example.com", api_key_name="user-key"
    )


@pytest.mark.django_db
def test_actor_for_system_key_has_key_name_and_no_user(env_api_key):
    raw_key, _ = env_api_key

    actor = actor_from_request(authenticated_http_request(raw_key))

    assert actor == Actor(user_id=None, email="", api_key_name="env-system")


@pytest.mark.django_db
def test_failing_sender_does_not_raise_from_the_committing_code(
    acme, admin_acme, flow, monkeypatch, settings, django_capture_on_commit_callbacks
):
    settings.USER_AUDIT_TRAIL_ENABLED = True

    def broken_sender_factory():
        raise RuntimeError("sender unavailable")

    monkeypatch.setattr(recorder, "get_user_audit_sender", broken_sender_factory)

    with user_action_context(request_as(admin_acme)):
        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            record_user_action(action=UserAction.UPDATED, org_id=acme.id, target=flow)

    assert len(callbacks) == 1


@pytest.mark.django_db
def test_failed_retention_read_leaves_the_callers_transaction_usable(
    acme, admin_acme, flow, sent_events, monkeypatch, django_capture_on_commit_callbacks
):
    def failing_retention_read(org_id, data_type):
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist")

    monkeypatch.setattr(recorder, "effective_retention_days_for_org", failing_retention_read)

    with user_action_context(request_as(admin_acme)), transaction.atomic():
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.UPDATED, org_id=acme.id, target=flow)
        assert Graph.objects.filter(pk=flow.pk).exists()

    assert sent_events == []


@pytest.mark.django_db
def test_a_record_rolled_back_with_its_savepoint_is_never_sent(
    acme, admin_acme, flow, sent_events, django_capture_on_commit_callbacks
):
    with user_action_context(request_as(admin_acme)):
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.CREATED, org_id=acme.id, target=flow)
            try:
                with transaction.atomic():
                    record_user_action(action=UserAction.DELETED, org_id=acme.id, target=flow)
                    raise RuntimeError("the delete failed")
            except RuntimeError:
                pass
            record_user_action(action=UserAction.UPDATED, org_id=acme.id, target=flow)

    assert [event.action for event in sent_events] == ["created", "updated"]
    assert sent_events[0].number < sent_events[1].number


@pytest.mark.django_db
def test_failed_record_number_read_leaves_the_callers_transaction_usable(
    acme, admin_acme, flow, sent_events, django_capture_on_commit_callbacks
):
    with user_action_context(request_as(admin_acme)), transaction.atomic():
        # Dropped inside the test's transaction, so it is back for the next test.
        with connection.cursor() as cursor:
            cursor.execute("DROP SEQUENCE user_action_record_number_seq")
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.UPDATED, org_id=acme.id, target=flow)
        assert Graph.objects.filter(pk=flow.pk).exists()

    assert sent_events == []


@pytest.mark.django_db
def test_an_action_with_no_target_is_dropped(
    acme, admin_acme, sent_events, django_capture_on_commit_callbacks
):
    with user_action_context(request_as(admin_acme)) as context:
        with django_capture_on_commit_callbacks(execute=True):
            record_user_action(action=UserAction.CREATED, org_id=acme.id, route="POST api/things/")

    assert sent_events == []
    assert not context.recorded


@pytest.mark.django_db
@pytest.mark.parametrize("in_a_request", [False, True])
def test_record_for_user_orgs_with_no_actor_records_nothing_and_never_raises(
    in_a_request, acme, sent_events, django_capture_on_commit_callbacks
):
    # A request no user made (a plugin's service account, an anonymous caller) has no actor.
    request = RequestFactory().post("/api/profile/")
    request.user = AnonymousUser()

    with django_capture_on_commit_callbacks(execute=True):
        if in_a_request:
            with user_action_context(request):
                record_for_user_orgs(action=UserAction.UPDATED, actor=None)
        else:
            record_for_user_orgs(action=UserAction.UPDATED, actor=None)

    assert sent_events == []


@pytest.mark.django_db
def test_describing_a_row_with_unloaded_columns_names_it_and_a_failure_leaves_the_transaction_usable(
    flow, sent_events, monkeypatch
):
    unloaded = Graph.objects.only("pk").get(pk=flow.pk)
    assert recorder.describe_for_record(unloaded).name == "Billing flow"

    def failing_describe(instance):
        # Fails on the server, which aborts the transaction unless a savepoint contains it.
        with connection.cursor() as cursor:
            cursor.execute("SELECT * FROM table_that_does_not_exist")

    monkeypatch.setattr(recorder, "describe", failing_describe)

    with transaction.atomic():
        assert recorder.describe_for_record(Graph.objects.only("pk").get(pk=flow.pk)) is None
        assert Graph.objects.filter(pk=flow.pk).exists()
