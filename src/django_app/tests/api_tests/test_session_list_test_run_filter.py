"""GET /api/sessions/?is_test_run= — split editor test runs from real runs."""

import pytest
from django.urls import reverse
from rest_framework import status

from tables.models import Graph
from tables.models.session_models import Session, SessionTrigger
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

LIST_URL = reverse("session-list")
TEST_RUN_KEY = SessionTrigger.TEST_RUN_EXTRA_KEY


def _session(graph, *, trigger_type=None, extra=None, session_status=Session.SessionStatus.END):
    session = Session.objects.create(graph=graph, status=session_status, variables={})
    if trigger_type is not None:
        SessionTrigger.objects.create(session=session, trigger_type=trigger_type, extra=extra or {})
    return session


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="test-run-filter-flow", org=acme)


@pytest.fixture
def sessions(acme_graph, beta):
    """One session per kind in acme, plus a test-run session in beta that must never leak."""
    beta_graph = Graph.objects.create(name="beta-test-run-filter-flow", org=beta)
    return {
        "manual": _session(acme_graph, trigger_type=SessionTrigger.TriggerType.MANUAL),
        "webhook_live": _session(
            acme_graph,
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            extra={"path": "orders", "config_id": None},
        ),
        "webhook_flag_false": _session(
            acme_graph,
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            extra={"path": "orders", TEST_RUN_KEY: False},
        ),
        "webhook_test_run": _session(
            acme_graph,
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            extra={"path": "orders", TEST_RUN_KEY: True},
            session_status=Session.SessionStatus.ERROR,
        ),
        "telegram_test_run": _session(
            acme_graph,
            trigger_type=SessionTrigger.TriggerType.TELEGRAM,
            extra={"chat_id": 7, TEST_RUN_KEY: True},
        ),
        "no_trigger": _session(acme_graph),
        "beta_test_run": _session(
            beta_graph,
            trigger_type=SessionTrigger.TriggerType.WEBHOOK,
            extra={TEST_RUN_KEY: True},
        ),
    }


def _ids(response):
    assert response.status_code == status.HTTP_200_OK, response.content
    return {row["id"] for row in response.data["results"]}


def _pks(sessions, *names):
    return {sessions[name].pk for name in names}


ACME_TEST_RUN = ("webhook_test_run", "telegram_test_run")
ACME_NON_TEST_RUN = ("manual", "webhook_live", "webhook_flag_false", "no_trigger")


@pytest.mark.django_db
class TestSessionListIsTestRunFilter:
    @pytest.mark.parametrize(
        "raw_value, detailed, expected",
        [
            ("true", "true", ACME_TEST_RUN),
            ("false", "false", ACME_NON_TEST_RUN),
            ("", "false", ACME_TEST_RUN + ACME_NON_TEST_RUN),
        ],
    )
    def test_filters_to_test_runs_or_the_rest_within_the_org(
        self, acme_admin_client, sessions, raw_value, detailed, expected
    ):
        response = acme_admin_client.get(LIST_URL, {"is_test_run": raw_value, "detailed": detailed})

        # The beta test-run session is never listed: the sets are exact.
        assert _ids(response) == _pks(sessions, *expected)
        assert response.data["count"] == len(expected)

    def test_filter_and_is_test_run_agree_on_non_boolean_flags(self, acme_admin_client, acme_graph):
        non_boolean_flag_sessions = [
            _session(
                acme_graph,
                trigger_type=SessionTrigger.TriggerType.WEBHOOK,
                extra={TEST_RUN_KEY: flag_value},
            )
            for flag_value in (1, "true")
        ]

        test_run_ids = _ids(acme_admin_client.get(LIST_URL, {"is_test_run": "true"}))
        other_ids = _ids(acme_admin_client.get(LIST_URL, {"is_test_run": "false"}))

        for session in non_boolean_flag_sessions:
            assert session.pk not in test_run_ids
            assert session.pk in other_ids
            assert session.trigger.is_test_run is False

