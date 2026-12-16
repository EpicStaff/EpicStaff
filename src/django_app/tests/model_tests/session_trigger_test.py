import pytest

from tables.models import PythonCode
from tables.models.graph_models import (
    ScheduleTriggerNode,
    TelegramTriggerNode,
    WebhookTriggerNode,
)
from tables.models.session_models import Session, SessionTrigger
from tables.serializers.model_serializers.session_serializers import (
    SessionLightSerializer,
    SessionSerializer,
)


@pytest.fixture
def session(graph) -> Session:
    return Session.objects.create(
        graph=graph, status=Session.SessionStatus.PENDING, variables={}
    )


@pytest.fixture
def schedule_trigger_node(graph) -> ScheduleTriggerNode:
    return ScheduleTriggerNode.objects.create(graph=graph, node_name="schedule_node")


def _webhook_trigger_node(graph):
    python_code = PythonCode.objects.create(code="def main(): return None")
    return WebhookTriggerNode.objects.create(
        graph=graph, node_name="webhook_node", python_code=python_code
    )


def _telegram_trigger_node(graph):
    return TelegramTriggerNode.objects.create(graph=graph, node_name="telegram_node")


@pytest.mark.parametrize(
    ("trigger_type", "source_field", "make_source"),
    [
        (
            SessionTrigger.TriggerType.SCHEDULE,
            "schedule_trigger_node",
            lambda graph: ScheduleTriggerNode.objects.create(graph=graph, node_name="s"),
        ),
        (SessionTrigger.TriggerType.WEBHOOK, "webhook_trigger_node", _webhook_trigger_node),
        (SessionTrigger.TriggerType.TELEGRAM, "telegram_trigger_node", _telegram_trigger_node),
        (SessionTrigger.TriggerType.MANUAL, None, None),
    ],
    ids=["schedule", "webhook", "telegram", "manual"],
)
@pytest.mark.django_db
def test_session_serializes_its_trigger_type_and_the_id_of_what_started_it(
    session, graph, trigger_type, source_field, make_source
):
    started_by = make_source(graph) if make_source else None
    SessionTrigger.objects.create(
        session=session,
        trigger_type=trigger_type,
        **({source_field: started_by} if source_field else {}),
    )

    data = SessionSerializer(session).data["trigger"]

    assert data["trigger_type"] == trigger_type
    assert data["trigger_id"] == (started_by.id if started_by else None)


@pytest.mark.django_db
def test_session_without_trigger_row_serializes_trigger_as_none(session):
    assert SessionSerializer(session).data["trigger"] is None
    assert SessionLightSerializer(session).data["trigger"] is None


@pytest.mark.django_db
def test_deleting_schedule_node_leaves_trigger_row_with_node_name_and_nulled_fk(
    session, schedule_trigger_node
):
    trigger = SessionTrigger.objects.create(
        session=session,
        trigger_type=SessionTrigger.TriggerType.SCHEDULE,
        node_name=schedule_trigger_node.node_name,
        schedule_trigger_node=schedule_trigger_node,
    )

    schedule_trigger_node.delete()
    trigger.refresh_from_db()

    assert trigger.schedule_trigger_node_id is None
    assert trigger.node_name == "schedule_node"
    assert trigger.trigger_id is None
