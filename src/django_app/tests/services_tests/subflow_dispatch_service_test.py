"""A Subflow node with "separate session" on starts its flow as a new, independent root session."""

import uuid
from datetime import datetime

import fakeredis
import pytest
from django.utils import timezone

from rbac.models import Organization
from tables.models import (
    Edge,
    EndNode,
    Graph,
    SessionCallback,
    StartNode,
    SubGraphNode,
)
from tables.models.graph_models import GraphSessionMessage
from tables.models.session_models import Session, SessionPrincipal, SessionTrigger
from tables.services import session_manager_service as session_manager_module
from tables.services.graph_message_store import GraphMessageStore
from tables.services.session_manager_service import SessionManagerService
from tables.services.soft_delete import DeleteService
from tables.services.subflow_dispatch_service import (
    MAX_DISPATCHES_PER_TREE,
    DispatchResult,
    SubflowDispatchService,
)
from tables.services.trigger_spec import TriggerSpec
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

PARENT_NOT_FOUND = "parent session not found"
PARENT_NOT_RUNNING = "parent session is not running"
NODE_NOT_FOUND = "subflow node not found"
LIMIT_REACHED = "dispatch limit reached"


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


def _runnable_flow(org, name: str) -> Graph:
    flow = Graph.objects.create(name=name, org=org)
    start = StartNode.objects.create(graph=flow, variables={})
    end = EndNode.objects.create(graph=flow, output_map={})
    Edge.objects.create(graph=flow, start_node_id=start.pk, end_node_id=end.pk)
    return flow


def _subflow_node(graph: Graph, subgraph: Graph | None, *, separate_session: bool) -> SubGraphNode:
    return SubGraphNode.objects.create(
        graph=graph,
        subgraph=subgraph,
        node_name=f"use {subgraph.name if subgraph else 'nothing'}",
        separate_session=separate_session,
    )


def _session(graph: Graph, *, status=Session.SessionStatus.RUN, trigger=None, **principal_fields):
    session = Session.objects.create(graph=graph, status=status)
    SessionTrigger.objects.create(session=session, **(trigger or TriggerSpec.manual()).to_fields())
    SessionPrincipal.objects.create(
        session=session, **(principal_fields or {"kind": SessionPrincipal.ActionKind.TRIGGER})
    )
    return session


def _dispatched_children(parent: Session):
    return Session.objects.filter(
        trigger__trigger_type=SessionTrigger.TriggerType.DISPATCHED_BY_FLOW,
        trigger__triggered_by_session=parent,
    )


def _add_children(
    parent: Session, count: int, *, inline: bool = False, root: Session | None = None
) -> None:
    trigger = (
        TriggerSpec.parent_flow(parent.pk)
        if inline
        else TriggerSpec.dispatched_by_flow(parent.pk, (root or parent).pk)
    )
    children = Session.objects.bulk_create(
        Session(
            graph=parent.graph,
            status=Session.SessionStatus.END,
            status_updated_at=timezone.now(),
            parent_session=parent if inline else None,
        )
        for _ in range(count)
    )
    SessionTrigger.objects.bulk_create(
        SessionTrigger(session=child, **trigger.to_fields()) for child in children
    )


@pytest.fixture
def parent_flow(acme):
    return _runnable_flow(acme, "Parent")


@pytest.fixture
def child_flow(acme):
    return _runnable_flow(acme, "Child")


@pytest.fixture
def dispatch_node(parent_flow, child_flow):
    return _subflow_node(parent_flow, child_flow, separate_session=True)


@pytest.fixture
def parent(parent_flow, admin_acme):
    return _session(
        parent_flow,
        kind=SessionPrincipal.ActionKind.USER,
        user=admin_acme,
        email=admin_acme.email,
    )


@pytest.mark.django_db
def test_dispatch_creates_root_session_with_dispatched_trigger(
    parent, dispatch_node, received_by_crew
):
    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {"client": {"name": "Ann"}})

    child = Session.objects.get(pk=result.session_id)
    assert result.started is True and result.error is None
    assert child.parent_session_id is None
    assert child.graph_id == dispatch_node.subgraph_id
    assert child.trigger.trigger_type == "dispatched_by_flow"
    assert child.trigger.triggered_by_session_id == parent.id
    assert (child.principal.kind, child.principal.user_id, child.principal.email) == (
        "user",
        parent.principal.user_id,
        parent.principal.email,
    )
    assert child.variables["client"]["name"] == "Ann"
    assert not SessionCallback.objects.filter(session=child).exists()
    assert [session_data.id for session_data in received_by_crew] == [child.id]


@pytest.mark.django_db
def test_test_run_parent_gives_test_run_child(parent_flow, dispatch_node, received_by_crew):
    parent = _session(parent_flow, trigger=TriggerSpec.manual().as_test_run())

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert Session.objects.get(pk=result.session_id).trigger.is_test_run is True


@pytest.mark.django_db
def test_parent_without_principal_row_gives_unknown_child_principal(
    parent_flow, dispatch_node, received_by_crew
):
    parent = _session(parent_flow)
    SessionPrincipal.objects.filter(session=parent).delete()

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert Session.objects.get(pk=result.session_id).principal.kind == "unknown"


@pytest.mark.django_db
def test_dispatch_node_inside_inline_subflow_is_accepted(acme, parent, child_flow, received_by_crew):
    inline_flow = _runnable_flow(acme, "Inline")
    _subflow_node(parent.graph, inline_flow, separate_session=False)
    node_in_inline_flow = _subflow_node(inline_flow, child_flow, separate_session=True)

    result = SubflowDispatchService().dispatch(parent.id, node_in_inline_flow.id, {})

    assert result.started is True
    assert Session.objects.get(pk=result.session_id).graph_id == child_flow.id


@pytest.mark.django_db
def test_inline_subflows_that_form_a_cycle_do_not_loop(acme, parent, child_flow, received_by_crew):
    inline_flow = _runnable_flow(acme, "Inline")
    _subflow_node(parent.graph, inline_flow, separate_session=False)
    _subflow_node(inline_flow, parent.graph, separate_session=False)
    node_in_inline_flow = _subflow_node(inline_flow, child_flow, separate_session=True)

    result = SubflowDispatchService().dispatch(parent.id, node_in_inline_flow.id, {})

    assert result.started is True


def _node_in_a_flow_reached_only_by_dispatch(parent, child_flow, acme, beta) -> int:
    dispatched_flow = _runnable_flow(acme, "Dispatched")
    _subflow_node(parent.graph, dispatched_flow, separate_session=True)
    return _subflow_node(dispatched_flow, child_flow, separate_session=True).id


def _node_in_the_same_session(parent, child_flow, acme, beta) -> int:
    return _subflow_node(parent.graph, child_flow, separate_session=False).id


def _deleted_node(parent, child_flow, acme, beta) -> int:
    node = _subflow_node(parent.graph, child_flow, separate_session=True)
    DeleteService.delete(node)
    return node.id


def _node_of_an_unrelated_flow(parent, child_flow, acme, beta) -> int:
    return _subflow_node(_runnable_flow(acme, "Unrelated"), child_flow, separate_session=True).id


def _unknown_node(parent, child_flow, acme, beta) -> int:
    return 999_999


def _node_to_another_organization_s_flow(parent, child_flow, acme, beta) -> int:
    return _subflow_node(parent.graph, _runnable_flow(beta, "Foreign"), separate_session=True).id


def _node_to_a_flow_binned_through_the_recycle_bin(parent, child_flow, acme, beta) -> int:
    node = _subflow_node(parent.graph, child_flow, separate_session=True)
    DeleteService.delete(child_flow)
    return node.id


def _node_to_a_binned_flow_keeping_the_link(parent, child_flow, acme, beta) -> int:
    node = _subflow_node(parent.graph, child_flow, separate_session=True)
    Graph.all_objects.filter(pk=child_flow.pk).update(active=False, soft_deleted_at=timezone.now())
    return node.id


def _node_without_subflow(parent, child_flow, acme, beta) -> int:
    return _subflow_node(parent.graph, None, separate_session=True).id


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_node", "error"),
    [
        (_node_in_a_flow_reached_only_by_dispatch, NODE_NOT_FOUND),
        (_node_in_the_same_session, NODE_NOT_FOUND),
        (_deleted_node, NODE_NOT_FOUND),
        (_node_of_an_unrelated_flow, NODE_NOT_FOUND),
        (_unknown_node, NODE_NOT_FOUND),
        (_node_to_another_organization_s_flow, "subflow not found"),
        (_node_to_a_flow_binned_through_the_recycle_bin, "subflow not found"),
        (_node_to_a_binned_flow_keeping_the_link, "subflow not found"),
        (_node_without_subflow, "subflow not found"),
    ],
)
def test_node_the_session_cannot_dispatch_is_refused(
    acme, beta, parent, child_flow, received_by_crew, make_node, error
):
    node_id = make_node(parent, child_flow, acme, beta)

    result = SubflowDispatchService().dispatch(parent.id, node_id, {})

    assert result == DispatchResult(started=False, session_id=None, error=error)
    assert not _dispatched_children(parent).exists()
    assert received_by_crew == []


@pytest.mark.django_db
def test_unknown_parent_is_refused(dispatch_node, received_by_crew):
    result = SubflowDispatchService().dispatch(999_999, dispatch_node.id, {})

    assert result == DispatchResult(started=False, session_id=None, error=PARENT_NOT_FOUND)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("status", "started"),
    [
        (Session.SessionStatus.PENDING, True),
        (Session.SessionStatus.RUN, True),
        (Session.SessionStatus.WAIT_FOR_USER, True),
        (Session.SessionStatus.END, False),
        (Session.SessionStatus.ERROR, False),
        (Session.SessionStatus.STOP, False),
        (Session.SessionStatus.EXPIRED, False),
    ],
)
def test_only_a_running_parent_may_dispatch(
    parent_flow, dispatch_node, received_by_crew, status, started
):
    parent = _session(parent_flow, status=status)

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert result.started is started
    assert _dispatched_children(parent).exists() is started
    if not started:
        assert result == DispatchResult(started=False, session_id=None, error=PARENT_NOT_RUNNING)


@pytest.mark.django_db
def test_inline_children_do_not_count_toward_the_limit(parent, dispatch_node, received_by_crew):
    _add_children(parent, MAX_DISPATCHES_PER_TREE, inline=True)

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert result.started is True


def _dispatched_in_tree(root: Session):
    return SessionTrigger.objects.filter(
        trigger_type=SessionTrigger.TriggerType.DISPATCHED_BY_FLOW, dispatch_root_session=root
    )


@pytest.fixture
def dispatch_chain(acme, admin_acme, received_by_crew):
    """F1 dispatches F2, F2 dispatches F3, F3 dispatches F4; one run of F1 went two deep.

    Returns the root session, its depth-1 and depth-2 dispatched sessions, and the
    dispatch node of each one's flow.
    """
    flows = [_runnable_flow(acme, f"F{number}") for number in range(1, 5)]
    nodes = [
        _subflow_node(flow, next_flow, separate_session=True)
        for flow, next_flow in zip(flows, flows[1:])
    ]
    root = _session(
        flows[0], kind=SessionPrincipal.ActionKind.USER, user=admin_acme, email=admin_acme.email
    )
    depth_1 = Session.objects.get(pk=SubflowDispatchService().dispatch(root.id, nodes[0].id, {}).session_id)
    depth_2 = Session.objects.get(pk=SubflowDispatchService().dispatch(depth_1.id, nodes[1].id, {}).session_id)
    return {
        "sessions": {"root": root, "depth_1": depth_1, "depth_2": depth_2},
        "nodes": {"root": nodes[0], "depth_1": nodes[1], "depth_2": nodes[2]},
    }


@pytest.mark.django_db
def test_dispatched_session_records_the_root_of_its_tree(dispatch_chain):
    sessions = dispatch_chain["sessions"]

    for depth in ("depth_1", "depth_2"):
        assert sessions[depth].trigger.dispatch_root_session_id == sessions["root"].id
    assert sessions["depth_2"].trigger.triggered_by_session_id == sessions["depth_1"].id
    assert sessions["root"].trigger.dispatch_root_session_id is None


@pytest.mark.django_db
@pytest.mark.parametrize("dispatcher", ["root", "depth_1", "depth_2"])
def test_limit_counts_the_whole_dispatch_tree(dispatch_chain, received_by_crew, dispatcher):
    sessions, nodes = dispatch_chain["sessions"], dispatch_chain["nodes"]
    root = sessions["root"]
    # Two dispatches are already in the tree; fill it to one short of the limit from
    # the deepest session, so no single parent is anywhere near the limit on its own.
    _add_children(sessions["depth_2"], MAX_DISPATCHES_PER_TREE - 3, root=root)

    last_slot = SubflowDispatchService().dispatch(
        sessions[dispatcher].id, nodes[dispatcher].id, {}
    )
    sessions_before = Session.objects.count()
    published_before = len(received_by_crew)
    refused = SubflowDispatchService().dispatch(sessions[dispatcher].id, nodes[dispatcher].id, {})

    assert last_slot.started is True
    assert Session.objects.get(pk=last_slot.session_id).trigger.dispatch_root_session_id == root.id
    assert refused == DispatchResult(started=False, session_id=None, error=LIMIT_REACHED)
    assert Session.objects.count() == sessions_before
    assert len(received_by_crew) == published_before
    assert _dispatched_in_tree(root).count() == MAX_DISPATCHES_PER_TREE


@pytest.mark.django_db
def test_new_run_of_the_root_flow_starts_a_new_tree(dispatch_chain, received_by_crew):
    sessions, nodes = dispatch_chain["sessions"], dispatch_chain["nodes"]
    _add_children(sessions["depth_2"], MAX_DISPATCHES_PER_TREE - 2, root=sessions["root"])
    new_run = _session(sessions["root"].graph)

    result = SubflowDispatchService().dispatch(new_run.id, nodes["root"].id, {})

    assert result.started is True
    assert Session.objects.get(pk=result.session_id).trigger.dispatch_root_session_id == new_run.id
    assert _dispatched_in_tree(new_run).count() == 1


@pytest.mark.django_db
def test_parent_whose_root_was_deleted_starts_a_new_tree(dispatch_chain, received_by_crew):
    sessions, nodes = dispatch_chain["sessions"], dispatch_chain["nodes"]
    _add_children(sessions["depth_2"], MAX_DISPATCHES_PER_TREE - 2, root=sessions["root"])
    sessions["root"].delete()

    result = SubflowDispatchService().dispatch(sessions["depth_1"].id, nodes["depth_1"].id, {})

    assert result.started is True
    child_trigger = Session.objects.get(pk=result.session_id).trigger
    assert child_trigger.dispatch_root_session_id == sessions["depth_1"].id
    assert child_trigger.triggered_by_session_id == sessions["depth_1"].id


@pytest.mark.django_db
def test_dispatch_elsewhere_in_the_tree_taking_the_last_slot_is_seen_under_the_lock(
    monkeypatch, dispatch_chain, received_by_crew
):
    sessions, nodes = dispatch_chain["sessions"], dispatch_chain["nodes"]
    _add_children(sessions["depth_1"], MAX_DISPATCHES_PER_TREE - 3, root=sessions["root"])
    admit = session_manager_module.assert_run_admitted

    def sibling_takes_the_last_slot_then_admit(subject):
        _add_children(sessions["root"], 1)
        return admit(subject)

    monkeypatch.setattr(
        session_manager_module, "assert_run_admitted", sibling_takes_the_last_slot_then_admit
    )
    sessions_before = Session.objects.count()

    result = SubflowDispatchService().dispatch(sessions["depth_2"].id, nodes["depth_2"].id, {})

    assert result == DispatchResult(started=False, session_id=None, error=LIMIT_REACHED)
    # Only the sibling added by the concurrent dispatch, not the refused child.
    assert Session.objects.count() == sessions_before + 1
    assert _dispatched_in_tree(sessions["root"]).count() == MAX_DISPATCHES_PER_TREE


@pytest.mark.django_db
def test_parent_stopped_while_the_child_is_built_gets_no_child(
    monkeypatch, parent, dispatch_node, received_by_crew
):
    admit = session_manager_module.assert_run_admitted

    def stop_parent_then_admit(subject):
        Session.objects.filter(pk=parent.pk).update(status=Session.SessionStatus.STOP)
        return admit(subject)

    monkeypatch.setattr(session_manager_module, "assert_run_admitted", stop_parent_then_admit)

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert result == DispatchResult(started=False, session_id=None, error=PARENT_NOT_RUNNING)
    assert not Session.objects.filter(graph=dispatch_node.subgraph).exists()
    assert received_by_crew == []


def _flow_with_unconnected_start(acme) -> Graph:
    flow = Graph.objects.create(name="Unconnected", org=acme)
    StartNode.objects.create(graph=flow, variables={})
    return flow


def _flow_that_runs_itself_inline(acme) -> Graph:
    flow = _runnable_flow(acme, "Cyclic")
    _subflow_node(flow, flow, separate_session=False)
    return flow


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("make_child_flow", "error"),
    [
        (_flow_with_unconnected_start, "subflow has no node connected to its start"),
        (_flow_that_runs_itself_inline, "subflow is not valid"),
    ],
)
def test_invalid_child_flow_reports_its_failed_session(
    acme, parent, received_by_crew, make_child_flow, error
):
    child_flow = make_child_flow(acme)
    node = _subflow_node(parent.graph, child_flow, separate_session=True)

    result = SubflowDispatchService().dispatch(parent.id, node.id, {})

    failed_child = Session.objects.get(graph=child_flow)
    assert result == DispatchResult(started=False, session_id=failed_child.id, error=error)
    assert failed_child.status == Session.SessionStatus.ERROR
    assert received_by_crew == []


@pytest.mark.django_db
def test_refused_run_reports_no_session(acme, parent, dispatch_node, received_by_crew):
    Organization.objects.filter(pk=acme.pk).update(is_active=False)

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    assert result == DispatchResult(started=False, session_id=None, error="subflow run was refused")
    assert not _dispatched_children(parent).exists()


def _no_crew_receives(**kwargs) -> int:
    return 0


def _publish_fails(**kwargs) -> int:
    raise RuntimeError("redis at 10.0.0.7 refused the connection")


@pytest.mark.django_db
@pytest.mark.parametrize("publish", [_no_crew_receives, _publish_fails])
def test_child_that_crew_never_gets_is_not_started(monkeypatch, parent, dispatch_node, publish):
    monkeypatch.setattr(SessionManagerService().redis_service, "publish_session_data", publish)

    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    [child] = _dispatched_children(parent)
    # The public error never carries the failure's own detail.
    assert result == DispatchResult(
        started=False, session_id=child.id, error="subflow could not be started"
    )


@pytest.mark.django_db
def test_parent_delete_keeps_child(parent, dispatch_node, received_by_crew):
    result = SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})

    parent.delete()

    child = Session.objects.get(pk=result.session_id)
    assert child.trigger.trigger_type == "dispatched_by_flow"
    assert child.trigger.triggered_by_session_id is None


@pytest.mark.django_db
def test_create_subgraph_sessions_ignores_dispatched_children(
    acme, parent, dispatch_node, received_by_crew
):
    inline_flow = _runnable_flow(acme, "Inline")
    SubflowDispatchService().dispatch(parent.id, dispatch_node.id, {})
    execution_id = str(uuid.uuid4())
    for message_type, payload in [
        ("subgraph_start", {"input": {}, "subgraph_id": inline_flow.id}),
        ("subgraph_finish", {"output": {}}),
    ]:
        GraphSessionMessage.objects.create(
            session=parent,
            created_at=datetime.fromisoformat("2026-12-01T10:00:00.000000Z"),
            name="inline #1",
            message_data={"message_type": message_type, "subgraph_execution_id": execution_id, **payload},
            node_type="SUBGRAPH",
            uuid=uuid.uuid4(),
        )

    GraphMessageStore(fakeredis.FakeRedis()).create_subgraph_sessions(parent.id)

    [inline_child] = Session.objects.filter(parent_session=parent)
    assert inline_child.graph_id == inline_flow.id
    assert _dispatched_children(parent).count() == 1
