import csv
import io
import uuid

import fakeredis
import pytest
from django.utils import timezone

from rbac.governance.users import UserManagementService
from tables.import_export.enums import EntityType
from tables.import_export.export_format_strategies import CsvExportFormatStrategy
from tables.import_export.export_tabular_projections.session import (
    SessionTabularProjection,
)
from tables.import_export.registry import entity_registry
from tables.import_export.services.export_service import ExportService
from tables.models.graph_models import Graph, GraphSessionMessage, ScheduleTriggerNode
from tables.models.session_models import Session, SessionPrincipal
from tables.services.graph_message_store import GraphMessageStore
from tables.services.schedule_trigger_service import ScheduleTriggerService
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from src.shared.models import GraphData, SessionData
from tests.helpers import UNRESTRICTED_EXPORT_POLICY


def _stub_publish(monkeypatch, session_manager: SessionManagerService | None = None):
    """Stub the run_session tail: the test graphs have no nodes to build SessionData
    from, and crew is not there to receive the Redis publish. The stand-in is a real,
    empty SessionData, so code that walks it keeps up with new fields."""
    sm = session_manager or SessionManagerService()

    def empty_session_data(session, start_node, token_budget=None, run_type=""):
        graph = GraphData(name="g", entrypoint="__end__", end_node=None)
        return SessionData(id=session.id, org_id=session.graph.org_id, audit_retention_days=0, graph=graph)

    monkeypatch.setattr(sm, "create_session_data", empty_session_data)
    monkeypatch.setattr(sm.redis_service, "publish_session_data", lambda **kwargs: 2)
    return sm


def _add_message(session_id: int) -> None:
    GraphSessionMessage.objects.create(
        session_id=session_id,
        created_at=timezone.now(),
        name="n1",
        execution_order=0,
        message_data={"message_type": "finish"},
        uuid=uuid.uuid4(),
    )


def _add_subgraph_message(session_id: int, message_type: str, exec_id: str, **extra):
    GraphSessionMessage.objects.create(
        session_id=session_id,
        created_at=timezone.now(),
        message_data={
            "message_type": message_type,
            "subgraph_execution_id": exec_id,
            **extra,
        },
        uuid=uuid.uuid4(),
    )


def _export(session_id: int) -> dict:
    data = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.SESSION,
            [session_id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    [exported] = data[EntityType.SESSION]
    return exported


def _export_csv_rows(session_id: int) -> list[dict]:
    data = (
        ExportService(entity_registry)
        .export_entities(
            EntityType.SESSION,
            [session_id],
            policy=UNRESTRICTED_EXPORT_POLICY,
        )
        .data
    )
    stream = io.StringIO(newline="")
    CsvExportFormatStrategy(SessionTabularProjection()).write(data, EntityType.SESSION, stream)
    reader = csv.DictReader(io.StringIO(stream.getvalue()))
    return list(reader)


@pytest.mark.django_db
def test_user_run_export_carries_the_principal_in_json_and_csv(
    default_org, regular_user, monkeypatch
):
    graph = Graph.objects.create(name="export-user-run", org=default_org)
    sm = _stub_publish(monkeypatch)
    session_id = sm.run_session(
        graph_id=graph.id,
        variables={},
        user=regular_user,
        trigger=TriggerSpec.manual(),
    )
    _add_message(session_id)

    exported = _export(session_id)
    rows = _export_csv_rows(session_id)

    principal = exported["session"]["principal"]
    assert {key: principal[key] for key in ("kind", "user", "email", "api_key", "api_key_name")} == {
        "kind": "user",
        "user": regular_user.id,
        "email": regular_user.email,
        "api_key": None,
        "api_key_name": None,
    }
    assert len(exported["messages"]) == 1
    assert [(row["started_by_type"], row["started_by"]) for row in rows] == [
        ("user", regular_user.email)
    ]


@pytest.mark.django_db
def test_export_csv_includes_principal_columns_for_trigger_run(
    default_org, monkeypatch
):
    graph = Graph.objects.create(name="export-csv-trigger", org=default_org)
    node = ScheduleTriggerNode.objects.create(graph=graph, node_name="sched", node_number=4)
    _stub_publish(monkeypatch)

    ScheduleTriggerService()._start_session(node)

    session = Session.objects.filter(graph=graph).order_by("-id").first()
    _add_message(session.id)

    rows = _export_csv_rows(session.id)

    assert len(rows) == 1
    assert rows[0]["started_by_type"] == "trigger"
    assert rows[0]["started_by"] == "sched #4"


@pytest.mark.django_db
def test_export_subflow_session_json_and_csv_do_not_crash_and_include_principal(
    default_org, regular_user, monkeypatch
):
    # Regression: subflow (subgraph) child sessions had no
    # SessionPrincipal at all, so "principal" exported as null and the CSV
    # export crashed with AttributeError on `None.get(...)`.
    root_graph = Graph.objects.create(name="export-subflow-root", org=default_org)
    child_graph = Graph.objects.create(name="export-subflow-child", org=default_org)
    sm = _stub_publish(monkeypatch)
    root_session_id = sm.run_session(
        graph_id=root_graph.id,
        variables={},
        user=regular_user,
        trigger=TriggerSpec.manual(),
    )

    _add_subgraph_message(
        root_session_id,
        "subgraph_start",
        "exec-export-subflow",
        subgraph_id=child_graph.id,
        input={},
        subgraph_execution_ids=[],
    )
    _add_subgraph_message(
        root_session_id,
        "subgraph_finish",
        "exec-export-subflow",
        output={"result": "ok"},
    )

    GraphMessageStore(fakeredis.FakeRedis()).create_subgraph_sessions(root_session_id)

    child_session = Session.objects.get(parent_session_id=root_session_id)
    _add_message(child_session.id)

    exported = _export(child_session.id)
    principal = exported["session"]["principal"]
    assert principal is not None
    assert principal["kind"] == "user"
    assert principal["user"] == regular_user.id
    assert principal["email"] == regular_user.email

    rows = _export_csv_rows(child_session.id)
    assert len(rows) == 1
    assert rows[0]["started_by_type"] == "user"
    assert rows[0]["started_by"] == regular_user.email


def _api_key_session_rows(default_org, kind, api_key, email) -> list[dict]:
    graph = Graph.objects.create(name="export-csv-api-key", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    SessionPrincipal.objects.create(session=session, kind=kind, api_key=api_key, email=email)
    _add_message(session.id)
    return _export_csv_rows(session.id)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("key_fixture", "kind", "with_email", "delete_key", "expected"),
    [
        pytest.param(
            "user_api_key", SessionPrincipal.ActionKind.API_KEY_USER, True, False,
            ("api_key", "user-key ({email})"), id="user-key",
        ),
        pytest.param(
            "env_api_key", SessionPrincipal.ActionKind.API_KEY_SYSTEM, False, False,
            ("system_api_key", "env-system"), id="system-key",
        ),
        pytest.param(
            "user_api_key", SessionPrincipal.ActionKind.API_KEY_USER, True, True,
            ("api_key", "{email}"), id="deleted-user-key-falls-back-to-email",
        ),
        pytest.param(
            "env_api_key", SessionPrincipal.ActionKind.API_KEY_SYSTEM, False, True,
            ("system_api_key", ""), id="deleted-system-key-is-empty",
        ),
    ],
)
def test_export_csv_started_by_an_api_key(
    request, default_org, regular_user, key_fixture, kind, with_email, delete_key, expected
):
    _, api_key = request.getfixturevalue(key_fixture)
    graph = Graph.objects.create(name="export-csv-api-key", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    SessionPrincipal.objects.create(
        session=session,
        kind=kind,
        api_key=api_key,
        email=regular_user.email if with_email else None,
    )
    _add_message(session.id)
    if delete_key:
        api_key.delete()

    [row] = _export_csv_rows(session.id)

    started_by_type, started_by = expected
    assert (row["started_by_type"], row["started_by"]) == (
        started_by_type,
        started_by.format(email=regular_user.email),
    )


@pytest.mark.django_db
def test_export_of_a_user_run_whose_user_was_deleted_names_no_one(default_org, django_user_model):
    actor = django_user_model.objects.create_user(
        email="export-actor@example.com", password="StrongPass123!", is_superadmin=True
    )
    starter = django_user_model.objects.create_user(
        email="export-starter@example.com", password="StrongPass123!"
    )
    graph = Graph.objects.create(name="export-deleted-user", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    SessionPrincipal.objects.create(
        session=session, kind=SessionPrincipal.ActionKind.USER, user=starter, email=starter.email
    )
    _add_message(session.id)
    UserManagementService().delete_user(
        actor=actor, target_user_id=starter.pk, verification_phrase=f"delete-{starter.email}"
    )

    principal = _export(session.id)["session"]["principal"]
    [row] = _export_csv_rows(session.id)

    assert (principal["kind"], principal["user"], principal["email"]) == ("user", None, None)
    assert (row["started_by_type"], row["started_by"]) == ("user", "")


@pytest.mark.django_db
def test_export_csv_started_by_unknown_or_missing_principal(default_org):
    [unknown_row] = _api_key_session_rows(
        default_org, SessionPrincipal.ActionKind.UNKNOWN, None, None
    )
    graph = Graph.objects.create(name="export-csv-no-principal", org=default_org)
    session = Session.objects.create(graph=graph, status=Session.SessionStatus.END)
    _add_message(session.id)
    [missing_row] = _export_csv_rows(session.id)

    assert (unknown_row["started_by_type"], unknown_row["started_by"]) == ("unknown", "")
    assert (missing_row["started_by_type"], missing_row["started_by"]) == ("unknown", "")
