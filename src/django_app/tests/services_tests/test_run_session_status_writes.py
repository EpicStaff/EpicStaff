import pytest

from src.shared.models import GraphData, SessionData
from tables.models.graph_models import Graph
from tables.models.session_models import Session
from tables.services.session_manager_service import SessionManagerService
from tables.services.trigger_spec import TriggerSpec
from utils.logger import logger

GRAPH_NAME = "status-writes-schema"


@pytest.fixture
def graph(default_org):
    return Graph.objects.create(name="status-writes", org=default_org)


@pytest.fixture
def session_manager(monkeypatch):
    session_manager = SessionManagerService()

    # A real, empty SessionData: the test graph has no nodes to build one from, and
    # code that walks the payload (storage demand, publishing) keeps up with new fields.
    def empty_session_data(session, **kwargs):
        graph = GraphData(name=GRAPH_NAME, entrypoint="__end__", end_node=None)
        return SessionData(id=session.id, org_id=session.graph.org_id, audit_retention_days=0, graph=graph)

    monkeypatch.setattr(session_manager, "create_session_data", empty_session_data)
    return session_manager


def _run(session_manager: SessionManagerService, graph: Graph, capture_on_commit) -> int:
    """Start a manual run and let its publish, deferred to the commit, happen."""
    with capture_on_commit(execute=True):
        return session_manager.run_session(
            graph_id=graph.id, variables={}, trigger=TriggerSpec.manual()
        )


def _latest_session(graph: Graph) -> Session:
    return Session.objects.filter(graph=graph).latest()


def _stub_publish(monkeypatch, session_manager: SessionManagerService, received_count: int):
    monkeypatch.setattr(
        session_manager.redis_service,
        "publish_session_data",
        lambda *, session_data, org_id, storage_credentials=None, storage_credentials_by_grant=None: (
            received_count
        ),
    )


@pytest.mark.django_db
def test_run_session_never_logs_variable_values(
    graph, session_manager, monkeypatch
):
    _stub_publish(monkeypatch, session_manager, received_count=1)
    messages: list[str] = []
    sink_id = logger.add(messages.append, level="TRACE", format="{message}")
    try:
        session_manager.run_session(
            graph_id=graph.id,
            variables={"files": {"report": {"base64_data": "VALUE_MUST_NOT_BE_LOGGED"}}},
            trigger=TriggerSpec.manual(),
        )
    finally:
        logger.remove(sink_id)

    assert "VALUE_MUST_NOT_BE_LOGGED" not in "".join(messages)


@pytest.mark.django_db
def test_status_written_by_crew_during_publish_is_kept(
    graph, session_manager, monkeypatch, django_capture_on_commit_callbacks
):
    def publish_and_finish_like_a_fast_crew(
        *, session_data, org_id, storage_credentials=None, storage_credentials_by_grant=None
    ):
        Session.objects.filter(graph=graph).update(status=Session.SessionStatus.END)
        return 1

    monkeypatch.setattr(
        session_manager.redis_service,
        "publish_session_data",
        publish_and_finish_like_a_fast_crew,
    )

    session_id = _run(session_manager, graph, django_capture_on_commit_callbacks)

    assert Session.objects.get(pk=session_id).status == Session.SessionStatus.END


# Outside a transaction, as a manual run from the API is: there the publish runs before
# run_session returns, and its failure reaches the caller.
@pytest.mark.django_db(transaction=True)
def test_failure_before_publish_marks_session_error(graph, session_manager, monkeypatch):
    def fail(*, session_data, org_id, storage_credentials=None, storage_credentials_by_grant=None):
        raise RuntimeError("redis is down")

    monkeypatch.setattr(session_manager.redis_service, "publish_session_data", fail)

    with pytest.raises(RuntimeError):
        session_manager.run_session(graph_id=graph.id, variables={}, trigger=TriggerSpec.manual())

    session = _latest_session(graph)
    assert session.status == Session.SessionStatus.ERROR
    assert session.finished_at is not None


@pytest.mark.parametrize(
    ("received_count", "expected_status"),
    [
        (0, Session.SessionStatus.ERROR),
        (1, Session.SessionStatus.PENDING),
        (3, Session.SessionStatus.PENDING),
    ],
    ids=["no-crew-received", "one-subscriber", "many-subscribers"],
)
@pytest.mark.django_db
def test_session_status_follows_whether_any_crew_received_it(
    graph,
    session_manager,
    monkeypatch,
    django_capture_on_commit_callbacks,
    received_count,
    expected_status,
):
    _stub_publish(monkeypatch, session_manager, received_count=received_count)

    session_id = _run(session_manager, graph, django_capture_on_commit_callbacks)

    assert Session.objects.get(pk=session_id).status == expected_status
