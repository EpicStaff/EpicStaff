"""A scheduled run reaches crew only once the transaction that created its session commits.

The schedule handler starts the session and then keeps writing (run counter, next fire
time) in the same transaction. Crew looks the session row up as soon as it hears of
it, so it must not hear before the row is committed, and must never hear of a session
whose transaction rolled back. Redis is mocked; the database and services are real.
"""

import json
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from storage_credentials.models import TemporaryStorageAccount
from tables.models import Graph, PythonCode, Session
from tables.models.graph_models import PythonNode, ScheduleTriggerNode, StartNode
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tests.services_tests.test_run_code_storage_credentials import (
    GATEWAY_PATH,
    ORG_CREDENTIALS_PATH,
    FakeStorageGateway,
)


class _RollBackAfterTheRun(Exception):
    pass


@pytest.fixture
def fireable_schedule_node(default_org):
    graph = Graph.objects.create(name="scheduled-flow", org=default_org)
    StartNode.objects.create(graph=graph, variables={"variables": {}})
    return ScheduleTriggerNode.objects.create(
        graph=graph,
        node_name="hourly",
        is_active=True,
        run_mode=ScheduleTriggerNode.RunMode.REPEAT,
        every=1,
        unit=ScheduleTriggerNode.TimeUnit.HOURS,
        start_date_time=timezone.now() - timedelta(hours=1),
        end_type=ScheduleTriggerNode.EndType.NEVER,
        next_run_date_time=timezone.now(),
    )


def _published_session_ids(redis_client_mock) -> list[int]:
    """Ids of the sessions published to crew on the session channel."""
    return [
        json.loads(call.args[1])["id"]
        for call in redis_client_mock.publish.call_args_list
        if call.args and call.args[0] == settings.SESSION_SCHEMA_CHANNEL
    ]


@pytest.mark.django_db
def test_scheduled_session_is_published_only_after_its_transaction_commits(
    fireable_schedule_node, redis_client_mock, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        ScheduleTriggerService().handle_schedule_trigger(fireable_schedule_node.pk)

        assert _published_session_ids(redis_client_mock) == []

    session = Session.objects.get(graph=fireable_schedule_node.graph)
    assert _published_session_ids(redis_client_mock) == [session.pk]


@pytest.mark.django_db
def test_scheduled_session_rolled_back_with_its_transaction_is_never_published(
    fireable_schedule_node, redis_client_mock, django_capture_on_commit_callbacks
):
    with django_capture_on_commit_callbacks(execute=True):
        with pytest.raises(_RollBackAfterTheRun):
            with transaction.atomic():
                ScheduleTriggerService().handle_schedule_trigger(fireable_schedule_node.pk)
                raise _RollBackAfterTheRun

    assert not Session.objects.exists()
    assert _published_session_ids(redis_client_mock) == []


@pytest.fixture
def storage_gateway(settings):
    settings.STORAGE_BUCKET_NAME = "bucket"
    fake = FakeStorageGateway()
    with (
        patch(GATEWAY_PATH, fake),
        patch(
            ORG_CREDENTIALS_PATH,
            return_value=SimpleNamespace(access_key="org-access", secret_key="org-secret"),
        ),
    ):
        yield fake


@pytest.mark.django_db
def test_scheduled_session_stopped_before_its_publish_is_not_published_and_loses_its_storage(
    fireable_schedule_node, redis_client_mock, storage_gateway, django_capture_on_commit_callbacks
):
    graph = fireable_schedule_node.graph
    # Python code makes the run issue a storage account before it is published.
    PythonNode.objects.create(
        graph=graph,
        node_name="uses storage",
        python_code=PythonCode.objects.create(code="def main(): return 1"),
    )

    with django_capture_on_commit_callbacks(execute=True):
        with transaction.atomic():
            ScheduleTriggerService().handle_schedule_trigger(fireable_schedule_node.pk)
            session = Session.objects.get(graph=graph)
            # A Stop lands after the session was built, before the publish.
            Session.objects.filter(pk=session.pk).update(status=Session.SessionStatus.STOP)

    assert storage_gateway.created, "the run issued no storage account to revoke"
    assert _published_session_ids(redis_client_mock) == []
    assert Session.objects.get(pk=session.pk).status == Session.SessionStatus.STOP
    assert sorted(storage_gateway.deleted) == [
        f"temp-access-{number}" for number in range(1, len(storage_gateway.created) + 1)
    ]
    assert not TemporaryStorageAccount.objects.filter(session_id=session.pk).exists()
