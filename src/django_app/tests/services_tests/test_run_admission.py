"""Every run entry point asks run admission first, and a refusal starts nothing.

The registered checks are replaced by test checks (`run_admission_fixtures`), so these tests
never depend on a real check. Redis is mocked; the database, views and services are real.
"""

import json
from datetime import timedelta

import pytest
from django.urls import reverse
from django.utils import timezone

from src.shared.models import trigger_config_id
from agents.models import AgentDefinition
from rbac.models import OrganizationUser
from tables.models import (
    Graph,
    NodeStorageAccessItem,
    NodeStorageAccessList,
    PythonCode,
    PythonCodeResult,
    PythonNode,
    Session,
)
from tables.models.graph_models import (
    GraphOrganizationUser,
    ScheduleTriggerNode,
    StartNode,
    StorageFile,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from realtime.models import RealtimeChannel
from realtime.models import (
    OpenAIRealtimeConfig,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
)
from tables.models.session_models import SessionPrincipal, SessionTrigger
from tables.models.webhook_models import WebhookTrigger
from tables.services.run_admission import (
    RunKind,
    RunSubject,
    assert_run_admitted,
    assert_still_admitted,
    register_run_admission_check,
    registered_run_admission_checks,
)
from tables.services.run_resources import ResourceRef, RunResourceCollector
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tables.services.session_manager_service import SessionManagerService
from tables.services.telegram_trigger_service import TelegramTriggerService
from tables.services.trigger_spec import TriggerSpec
from tables.services.webhook_trigger_service import WebhookTriggerService
from tests.fixtures import _make_secret
from tests.sealed_values import open_sealed
from tests.services_tests.run_admission_fixtures import *  # noqa: F401,F403
from tests.services_tests.run_admission_fixtures import (
    REFUSAL_CONTEXT,
    REFUSAL_MESSAGE,
    RecordingCheck,
    RefusedForTestError,
    RefusingCheck,
)
from tests.services_tests.session_trigger_creation_test import (
    _empty_session_data,
    _stub_publish,
)


def _assert_refusal_envelope(response) -> None:
    assert response.status_code == 409, response.content
    assert response.json() == {
        "type": "client_error",
        "errors": [
            {
                "code": "test_refused",
                "detail": REFUSAL_MESSAGE,
                "attr": None,
                "context": REFUSAL_CONTEXT,
            }
        ],
    }


@pytest.fixture
def flow(default_org):
    graph = Graph.objects.create(name="admission-flow", org=default_org)
    StartNode.objects.create(graph=graph, variables={"variables": {}})
    return graph


# --- The seam ---------------------------------------------------------------------------


def test_registering_a_check_class_again_keeps_the_first_check(run_admission_checks):
    first, second = RecordingCheck(), RecordingCheck()

    register_run_admission_check(first)
    register_run_admission_check(second)

    assert registered_run_admission_checks() == (first,)


def test_checks_run_in_registration_order_and_the_first_refusal_wins(run_admission_checks):
    class CheckAfterTheRefusal(RecordingCheck):
        pass

    admitting, refusing, after = RecordingCheck(), RefusingCheck(), CheckAfterTheRefusal()
    for check in (admitting, refusing, after):
        register_run_admission_check(check)
    subject = RunSubject(RunKind.CODE, 5, 7)

    with pytest.raises(RefusedForTestError):
        assert_run_admitted(subject)

    assert registered_run_admission_checks() == (admitting, refusing, after)
    assert admitting.subjects == [subject]
    assert refusing.subjects == [subject]
    assert after.subjects == []


class RemembersWhatItFound(RecordingCheck):
    def __init__(self, found):
        super().__init__()
        self.found = found
        self.handed_back = []

    def check(self, subject: RunSubject) -> object:
        super().check(subject)
        return self.found

    def recheck(self, subject: RunSubject, first_look: object) -> None:
        self.handed_back.append((subject, first_look))


def test_a_recheck_hands_each_check_what_it_found_the_first_time(run_admission_checks):
    first, second = RemembersWhatItFound("first walk"), RemembersWhatItFound(None)
    run_admission_checks.extend([first, second])
    subject = RunSubject(RunKind.FLOW, 5, 7)

    admission = assert_run_admitted(subject)
    assert_still_admitted(admission)

    assert admission.first_looks == ((first, "first walk"), (second, None))
    assert first.handed_back == [(subject, "first walk")]
    assert second.handed_back == [(subject, None)]
    assert first.subjects == second.subjects == [subject]


def test_a_recheck_refuses_with_the_first_check_that_now_refuses(run_admission_checks):
    class CheckAfterTheRefusal(RecordingCheck):
        pass

    refusing_now = RefusingFromTheSecondCheck()
    after = CheckAfterTheRefusal()
    run_admission_checks.extend([refusing_now, after])
    admission = assert_run_admitted(RunSubject(RunKind.CODE, 5, 7))

    with pytest.raises(RefusedForTestError):
        assert_still_admitted(admission)

    assert len(after.subjects) == 1


# --- Flow runs: run_session covers every caller -----------------------------------------


@pytest.mark.django_db
def test_a_refused_run_session_writes_and_publishes_nothing(
    refusing_check, flow, regular_user, redis_client_mock
):
    with pytest.raises(RefusedForTestError):
        SessionManagerService().run_session(
            graph_id=flow.pk, variables={}, user=regular_user, trigger=TriggerSpec.manual()
        )

    assert not Session.objects.exists()
    assert not SessionTrigger.objects.exists()
    assert not SessionPrincipal.objects.exists()
    assert not GraphOrganizationUser.objects.filter(graph=flow).exists()
    redis_client_mock.publish.assert_not_called()
    assert refusing_check.subjects == [RunSubject(RunKind.FLOW, flow.pk, flow.org_id)]


@pytest.mark.django_db
def test_an_admitted_run_session_creates_the_rows_a_refusal_must_not(
    run_admission_checks, flow, regular_user, monkeypatch
):
    """The control for the test above: the same run, admitted, writes every row it checks."""
    session_id = _stub_publish(monkeypatch).run_session(
        graph_id=flow.pk, variables={}, user=regular_user, trigger=TriggerSpec.manual()
    )

    membership = OrganizationUser.objects.get(user=regular_user, org=flow.org)
    assert SessionTrigger.objects.filter(session_id=session_id).exists()
    assert SessionPrincipal.objects.filter(session_id=session_id).exists()
    assert GraphOrganizationUser.objects.filter(graph=flow, organization_user=membership).exists()


class RefusingFromTheSecondCheck(RecordingCheck):
    """Admits a run's first check and refuses the next, as a suspension in between would."""

    def check(self, subject: RunSubject) -> None:
        super().check(subject)
        if len(self.subjects) > 1:
            raise RefusedForTestError("suspended-meanwhile")


@pytest.fixture
def refused_before_the_publish(run_admission_checks):
    check = RefusingFromTheSecondCheck()
    run_admission_checks.append(check)
    yield check


@pytest.fixture
def built_and_published(monkeypatch):
    """Build no real session payload, and record what would be published and revoked."""
    session_manager = SessionManagerService()
    published, revoked = [], []
    monkeypatch.setattr(
        session_manager, "create_session_data", lambda session, **kwargs: _empty_session_data()
    )
    monkeypatch.setattr(
        session_manager.redis_service,
        "publish_session_data",
        lambda **kwargs: published.append(kwargs) or 1,
    )
    from storage_credentials.services.session_credential_service import (
        session_credential_service,
    )

    monkeypatch.setattr(session_credential_service, "revoke_for_session", revoked.append)
    yield published, revoked


@pytest.mark.django_db
def test_a_run_refused_just_before_the_publish_is_stopped_and_never_published(
    refused_before_the_publish, built_and_published, flow, regular_user
):
    published, revoked = built_and_published

    with pytest.raises(RefusedForTestError):
        SessionManagerService().run_session(
            graph_id=flow.pk, variables={}, user=regular_user, trigger=TriggerSpec.manual()
        )

    session = Session.objects.get(graph=flow)
    assert session.status == Session.SessionStatus.STOP
    assert session.status_data == {"reason": REFUSAL_MESSAGE}
    assert session.finished_at is not None
    assert published == []
    assert revoked == [session.pk]
    assert refused_before_the_publish.subjects == [
        RunSubject(RunKind.FLOW, flow.pk, flow.org_id)
    ] * 2


@pytest.mark.django_db
def test_run_session_endpoint_answers_a_refusal_before_the_publish_with_the_same_409(
    refused_before_the_publish, built_and_published, flow, auth_client
):
    published, _ = built_and_published

    response = auth_client.post("/api/run-session/", {"graph_id": flow.pk}, format="json")

    _assert_refusal_envelope(response)
    assert published == []
    assert list(Session.objects.filter(graph=flow).values_list("status", flat=True)) == [
        Session.SessionStatus.STOP
    ]


@pytest.mark.django_db
def test_run_session_endpoint_answers_a_refusal_with_its_409_envelope(
    refusing_check, flow, auth_client, redis_client_mock
):
    response = auth_client.post("/api/run-session/", {"graph_id": flow.pk}, format="json")

    _assert_refusal_envelope(response)
    assert not Session.objects.exists()
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_trigger_test_run_endpoint_answers_a_refusal_with_409(
    refusing_check, flow, default_org, auth_client, redis_client_mock
):
    node = WebhookTriggerNode.objects.create(
        graph=flow,
        node_name="Incoming",
        webhook_trigger=WebhookTrigger.objects.create(path="admission-test-run", org=default_org),
        python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
    )

    response = auth_client.post(
        reverse("run-session-test"),
        {"graph_id": flow.pk, "node_type": "webhook-trigger", "node_id": node.pk, "payload": {}},
        format="json",
    )

    _assert_refusal_envelope(response)
    assert not Session.objects.exists()
    assert refusing_check.subjects == [RunSubject(RunKind.FLOW, flow.pk, default_org.pk)]


class RefusesRunsUsing:
    """Refuses a run whose collected resources include `refused`, as a suspension would."""

    def __init__(self, refused):
        self.refused = refused

    def check(self, subject: RunSubject) -> None:
        if self.refused in RunResourceCollector().collect(subject).refs:
            raise RefusedForTestError("uses-a-refused-row")

    def recheck(self, subject: RunSubject, first_look: object) -> None:
        self.check(subject)


# --- Realtime and voice channels --------------------------------------------------------


@pytest.fixture
def voice_agent(default_org):
    agent_definition = AgentDefinition.objects.create(org=default_org, name="admission-voice")
    RealtimeAgentDefinition.objects.create(agent_definition=agent_definition)
    return agent_definition


@pytest.mark.django_db
def test_realtime_init_answers_a_refusal_with_409_for_a_person(
    refusing_check, voice_agent, auth_client, redis_client_mock
):
    response = auth_client.post(
        "/api/init-realtime/", {"agent_definition_id": voice_agent.pk}, format="json"
    )

    _assert_refusal_envelope(response)
    assert not RealtimeAgentChat.objects.exists()
    redis_client_mock.publish.assert_not_called()
    assert refusing_check.subjects == [
        RunSubject(RunKind.REALTIME, voice_agent.pk, voice_agent.org_id)
    ]


@pytest.mark.django_db
def test_realtime_init_answers_a_refusal_with_409_for_the_voice_bridge(
    refusing_check, voice_agent, api_client, env_api_key, redis_client_mock
):
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key)

    response = api_client.post(
        "/api/init-realtime/", {"agent_definition_id": voice_agent.pk}, format="json"
    )

    _assert_refusal_envelope(response)
    assert not RealtimeAgentChat.objects.exists()
    redis_client_mock.publish.assert_not_called()
    assert refusing_check.subjects == [
        RunSubject(RunKind.REALTIME, voice_agent.pk, voice_agent.org_id)
    ]


@pytest.mark.django_db
def test_voice_channel_lookup_answers_a_refusal_with_409(
    refusing_check, default_org, api_client, env_api_key
):
    channel = RealtimeChannel.objects.create(name="admission-channel", org=default_org)
    raw_key, _ = env_api_key
    api_client.credentials(HTTP_X_API_KEY=raw_key)

    response = api_client.get(
        reverse("realtimechannel-lookup-by-token"), {"token": str(channel.token)}
    )

    _assert_refusal_envelope(response)
    assert refusing_check.subjects == [
        RunSubject(RunKind.VOICE_CHANNEL, channel.pk, default_org.pk)
    ]


@pytest.mark.django_db
def test_realtime_init_is_refused_when_the_agent_s_realtime_config_uses_a_refused_secret(
    run_admission_checks, default_org, auth_client, redis_client_mock
):
    refused = _make_secret(default_org, "admission-realtime-key", "sk-refused")
    agent = AgentDefinition.objects.create(org=default_org, name="admission-realtime")
    RealtimeAgentDefinition.objects.create(
        agent_definition=agent,
        openai_config=OpenAIRealtimeConfig.objects.create(
            custom_name="admission-openai", api_key_secret=refused, org=default_org
        ),
    )
    run_admission_checks.append(RefusesRunsUsing(ResourceRef("tables.Secret", refused.pk)))

    response = auth_client.post(
        "/api/init-realtime/", {"agent_definition_id": agent.pk}, format="json"
    )

    _assert_refusal_envelope(response)
    redis_client_mock.publish.assert_not_called()


@pytest.mark.django_db
def test_a_refused_secret_named_in_the_realtime_config_override_is_never_used(
    run_admission_checks, default_org, auth_client, redis_client_mock
):
    refused = _make_secret(default_org, "admission-override-key", "sk-refused-override")
    agent = AgentDefinition.objects.create(org=default_org, name="admission-override")
    RealtimeAgentDefinition.objects.create(
        agent_definition=agent,
        openai_config=OpenAIRealtimeConfig.objects.create(
            custom_name="admission-own-openai",
            api_key_secret=_make_secret(default_org, "admission-own-key", "sk-own"),
            org=default_org,
        ),
    )
    run_admission_checks.append(RefusesRunsUsing(ResourceRef("tables.Secret", refused.pk)))

    response = auth_client.post(
        "/api/init-realtime/",
        {"agent_definition_id": agent.pk, "config": {"rt_api_key_secret_id": refused.pk}},
        format="json",
    )

    assert response.status_code == 201, response.content
    published = "".join(str(call) for call in redis_client_mock.publish.call_args_list)
    assert "sk-refused-override" not in published
    _channel, body = redis_client_mock.publish.call_args[0]
    assert open_sealed(json.loads(body)["rt_api_key"]) == "sk-own"


# --- Code test runs ---------------------------------------------------------------------


@pytest.fixture
def python_node(flow):
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonNode.objects.create(graph=flow, python_code=python_code, node_name="code")


@pytest.mark.django_db
@pytest.mark.parametrize("addressed_by", ["code-id", "target"])
def test_a_refused_code_run_answers_409_and_writes_no_result(
    refusing_check, python_node, auth_client, redis_client_mock, addressed_by
):
    if addressed_by == "code-id":
        body = {"python_code_id": python_node.python_code_id, "variables": {}}
    else:
        body = {"target": {"type": "python_node", "id": python_node.pk}, "variables": {}}

    response = auth_client.post("/api/run-python-code/", body, format="json")

    _assert_refusal_envelope(response)
    assert not PythonCodeResult.objects.exists()
    redis_client_mock.publish.assert_not_called()
    assert refusing_check.subjects == [
        RunSubject(RunKind.CODE, python_node.python_code_id, python_node.graph.org_id)
    ]


@pytest.mark.django_db
def test_a_code_test_run_whose_file_access_list_names_a_refused_file_is_refused(
    run_admission_checks,
    flow,
    default_org,
    auth_client,
    redis_client_mock,
):
    listed = StorageFile.objects.create(org=default_org, name="input.csv", path="input.csv")
    access_list = NodeStorageAccessList.objects.create()
    NodeStorageAccessItem.objects.create(
        access_list=access_list, storage_file=listed, can_view="allow"
    )
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    node = PythonNode.objects.create(graph=flow, python_code=code, storage_access_list=access_list)
    run_admission_checks.append(RefusesRunsUsing(ResourceRef("tables.StorageFile", listed.pk)))

    response = auth_client.post(
        "/api/run-python-code/",
        {"target": {"type": "python_node", "id": node.pk}, "variables": {}},
        format="json",
    )

    assert response.status_code == 409, response.content
    assert not PythonCodeResult.objects.exists()


# --- Triggers: refused quietly ----------------------------------------------------------


@pytest.fixture
def schedule_node(flow):
    return ScheduleTriggerNode.objects.create(
        graph=flow,
        node_name="every minute",
        is_active=True,
        next_run_date_time=timezone.now() + timedelta(minutes=1),
        current_runs=2,
    )


def _schedule_state(node: ScheduleTriggerNode) -> tuple:
    node.refresh_from_db()
    return node.current_runs, node.next_run_date_time, node.is_active, node.updated_at


@pytest.mark.django_db
def test_a_refused_schedule_tick_changes_nothing(
    refusing_check, schedule_node, redis_client_mock
):
    before = _schedule_state(schedule_node)
    redis_client_mock.reset_mock()

    ScheduleTriggerService().handle_schedule_trigger(schedule_node.pk)

    assert _schedule_state(schedule_node) == before
    assert not Session.objects.exists()
    redis_client_mock.publish.assert_not_called()
    assert refusing_check.subjects == [
        RunSubject(RunKind.FLOW, schedule_node.graph_id, schedule_node.graph.org_id)
    ]


@pytest.fixture
def two_flows_on_one_path(default_org):
    refused = Graph.objects.create(name="refused-flow", org=default_org)
    admitted = Graph.objects.create(name="admitted-flow", org=default_org)
    return refused, admitted


@pytest.mark.django_db
def test_a_refused_webhook_node_starts_nothing_and_the_other_node_still_runs(
    run_admission_checks, two_flows_on_one_path, default_org, monkeypatch
):
    refused, admitted = two_flows_on_one_path
    trigger = WebhookTrigger.objects.create(path="admission-hook", org=default_org)
    for graph, node_name in ((refused, "refused"), (admitted, "admitted")):
        WebhookTriggerNode.objects.create(
            graph=graph,
            node_name=node_name,
            webhook_trigger=trigger,
            python_code=PythonCode.objects.create(code="def main(**kwargs): ..."),
        )
    run_admission_checks.append(RefusingCheck(refuses=lambda subject: subject.subject_id == refused.pk))
    _stub_publish(monkeypatch)

    WebhookTriggerService().handle_webhook_trigger(
        path="admission-hook", payload={}, config_id=trigger_config_id(default_org.id, "admission-hook")
    )

    assert not Session.objects.filter(graph=refused).exists()
    assert Session.objects.filter(graph=admitted).count() == 1


@pytest.mark.django_db
def test_a_refused_telegram_node_starts_nothing_and_the_other_node_still_runs(
    run_admission_checks,
    two_flows_on_one_path,
    default_org,
    monkeypatch,
    mock_telegram_service,
):
    refused, admitted = two_flows_on_one_path
    trigger = WebhookTrigger.objects.create(path="admission-bot", org=default_org)
    TelegramTriggerNode.objects.create(graph=refused, node_name="refused", webhook_trigger=trigger)
    TelegramTriggerNode.objects.create(graph=admitted, node_name="admitted", webhook_trigger=trigger)
    run_admission_checks.append(RefusingCheck(refuses=lambda subject: subject.subject_id == refused.pk))
    _stub_publish(monkeypatch)

    TelegramTriggerService().handle_telegram_trigger(
        path="admission-bot", payload={}, config_id=trigger_config_id(default_org.id, "admission-bot")
    )

    assert not Session.objects.filter(graph=refused).exists()
    assert Session.objects.filter(graph=admitted).count() == 1
