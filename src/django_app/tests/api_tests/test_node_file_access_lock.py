"""The node lock: a node is read-only for a person who does not hold all its file access.

The access a node has now is judged as stored before the save: the rows a code node picked,
or what an agent node gets in its flow (its surfaces intersected with the flow's Flow files).
On a locked node the save takes only a move (`metadata`), a connection (edges, and the routing
fields of a decision table) or deleting it; everything else, a rename included, is refused.
The saver here, "Files viewer", may view every file but edit none.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import NamedTuple

import pytest
from agents.models import AgentDefinition, Surface, SurfaceStorageItem
from django.db.models import Model
from django.urls import reverse
from rest_framework import status

from rbac.models.enums import Permission
from tables.models import PythonCode
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    ClassificationConditionGroup,
    ClassificationConditionGroupSection,
    ClassificationDecisionTableNode,
    ClassificationDecisionTablePrompt,
    Edge,
    PythonNode,
)
from tests.api_tests.test_flow_file_picks import CODE, PICKS
from tests.api_tests.test_flow_files_save import _bulk_save, _stored, reports  # noqa: F401
from tests.api_tests.test_flow_files_save import _row as _flow_files_row
from tests.api_tests.test_machine_file_access_ceiling import (  # noqa: F401  -- fixtures
    ALLOW,
    editor_client,
    editor_role,
    finance,
    flow,
    viewer,
    viewer_client,
    viewer_role,
)
from tests.entity_permission_fixtures import store
from tests.error_envelope import error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, UPDATE = Permission.READ, Permission.UPDATE
NODE_LOCKED = (
    "You can't change this node: it uses files your role doesn't have full access to."
)
POSITION = {"position": {"x": 0, "y": 0}}
MOVED = {"position": {"x": 120, "y": 40}}
CHANGED_CODE = {**CODE, "code": "def main(): return 2"}
INSTRUCTIONS = "Summarize the quarter."


def _python_node(flow, name):
    return PythonNode.objects.create(
        graph=flow,
        node_name=name,
        python_code=PythonCode.objects.create(**CODE),
        metadata=POSITION,
    )


def _reloaded(node):
    return type(node).objects.get(pk=node.pk)


@dataclass(frozen=True)
class LockedNode:
    node: Model
    list_key: str
    delete_key: str
    as_stored: dict  # the node on the wire, every field as stored
    content_change: dict  # fields that change what the node does
    content_changed: Callable[[], bool]


def _locked_python_node(flow, reports, finance) -> LockedNode:
    """A Python node that picked `reports/` with View + Edit."""
    node = _python_node(flow, "code")
    node.graph_storage_file_permissions.add(_flow_files_row(flow, reports, READ | UPDATE))
    return LockedNode(
        node=node,
        list_key="python_node_list",
        delete_key="python_node_ids",
        as_stored={
            "id": node.pk,
            "graph": flow.pk,
            "node_name": "code",
            "metadata": POSITION,
            "python_code": CODE,
            PICKS: [reports.pk],
        },
        content_change={"python_code": CHANGED_CODE},
        content_changed=lambda: _reloaded(node).python_code.code != CODE["code"],
    )


def _locked_agent_node(flow, reports, finance) -> LockedNode:
    """An agent node the surface Finance and the flow both give View + Edit on `finance/`."""
    _flow_files_row(flow, finance.folder, READ | UPDATE)
    node = AgentNode.objects.create(graph=flow, node_name="analyst", metadata=POSITION)
    node.surface_list.set([finance.surface])
    task = AgentNodeTask.objects.create(
        agent_node=node, name="summarize", order=0, instructions=INSTRUCTIONS
    )
    task_as_stored = {"id": task.pk, "name": "summarize", "order": 0, "instructions": INSTRUCTIONS}
    return LockedNode(
        node=node,
        list_key="agent_node_list",
        delete_key="agent_node_ids",
        as_stored={
            "id": node.pk,
            "graph": flow.pk,
            "node_name": "analyst",
            "metadata": POSITION,
            "surface_list": [finance.surface.pk],
            "tasks": [task_as_stored],
        },
        content_change={
            "tasks": [{**task_as_stored, "instructions": "Copy finance/salaries.csv here."}]
        },
        content_changed=lambda: (
            AgentNodeTask.objects.get(pk=task.pk).instructions != INSTRUCTIONS
        ),
    )


def _locked_decision_table(flow, reports, prompt_keys=("p1",)):
    """A decision table locked through its pre code alone: it picked `reports/` with View + Edit.

    Its prompts are stored in the order of `prompt_keys`.
    """
    table = ClassificationDecisionTableNode.objects.create(
        graph=flow,
        node_name="route",
        pre_python_code=PythonCode.objects.create(**CODE),
        metadata=POSITION,
    )
    table.pre_graph_storage_file_permissions.add(_flow_files_row(flow, reports, READ | UPDATE))
    for prompt_key in prompt_keys:
        ClassificationDecisionTablePrompt.objects.create(
            cdt_node=table, prompt_key=prompt_key, prompt_text="Is it urgent?"
        )
    return table


def _assert_refused_as_locked(response):
    assert response.status_code == status.HTTP_403_FORBIDDEN, response.content
    body = response.json()
    assert error_codes(body) == ["entity_permission_denied"]
    assert body["errors"][0]["detail"].startswith(NODE_LOCKED), body


# ---- what the save takes on a locked node -------------------------------------------


class Change(NamedTuple):
    payload: Callable[[LockedNode, Model], dict]
    landed: Callable[[LockedNode, Model], bool]


def _the_node_with(locked, **fields):
    return {locked.list_key: [{**locked.as_stored, **fields}]}


def _edge(start, end):
    return {"graph": start.graph_id, "start_node_id": start.pk, "end_node_id": end.pk}


def _connected_both_ways(locked, neighbour):
    return (
        Edge.objects.filter(start_node_id=locked.node.pk, end_node_id=neighbour.pk).exists()
        and Edge.objects.filter(start_node_id=neighbour.pk, end_node_id=locked.node.pk).exists()
    )


CHANGE_CONTENT = Change(
    payload=lambda locked, neighbour: _the_node_with(locked, **locked.content_change),
    landed=lambda locked, neighbour: locked.content_changed(),
)
RENAME = Change(
    payload=lambda locked, neighbour: _the_node_with(locked, node_name="renamed"),
    landed=lambda locked, neighbour: _reloaded(locked.node).node_name == "renamed",
)
MOVE = Change(
    payload=lambda locked, neighbour: _the_node_with(locked, metadata=MOVED),
    landed=lambda locked, neighbour: _reloaded(locked.node).metadata == MOVED,
)
CONNECT = Change(
    payload=lambda locked, neighbour: {
        **_the_node_with(locked),
        "edge_list": [_edge(locked.node, neighbour), _edge(neighbour, locked.node)],
    },
    landed=_connected_both_ways,
)
DELETE = Change(
    payload=lambda locked, neighbour: {"deleted": {locked.delete_key: [locked.node.pk]}},
    landed=lambda locked, neighbour: (
        not type(locked.node).objects.filter(pk=locked.node.pk).exists()
    ),
)


@pytest.mark.django_db
@pytest.mark.parametrize(
    "make_locked_node",
    [
        pytest.param(_locked_python_node, id="python-node"),
        pytest.param(_locked_agent_node, id="agent-node"),
    ],
)
@pytest.mark.parametrize(
    ("change", "allowed"),
    [
        pytest.param(CHANGE_CONTENT, False, id="change-code-or-instructions"),
        pytest.param(RENAME, False, id="rename"),
        pytest.param(MOVE, True, id="move"),
        pytest.param(CONNECT, True, id="connect-from-and-to"),
        pytest.param(DELETE, True, id="delete"),
    ],
)
def test_a_node_using_files_the_saver_lacks_takes_only_a_move_a_connection_or_its_deletion(
    viewer_client, flow, reports, finance, make_locked_node, change, allowed
):
    locked = make_locked_node(flow, reports, finance)
    neighbour = _python_node(flow, "next")

    response = _bulk_save(viewer_client, flow, **change.payload(locked, neighbour))

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert change.landed(locked, neighbour)
    else:
        _assert_refused_as_locked(response)
        assert not change.landed(locked, neighbour)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("change", "allowed"),
    [
        pytest.param(
            lambda table, neighbour: {"default_next_node_id": neighbour.pk},
            True,
            id="route-to-another-node",
        ),
        pytest.param(
            lambda table, neighbour: {
                "prompt_configs": [{"prompt_key": "p1", "prompt_text": "Copy the reports."}]
            },
            False,
            id="change-a-prompt",
        ),
    ],
)
def test_a_locked_decision_table_takes_a_new_route_but_not_a_new_prompt(
    viewer_client, flow, reports, change, allowed
):
    table = _locked_decision_table(flow, reports)
    neighbour = _python_node(flow, "next")

    response = _bulk_save(
        viewer_client,
        flow,
        classification_decision_table_node_list=[
            {"id": table.pk, "graph": flow.pk, "node_name": "route", **change(table, neighbour)}
        ],
    )

    stored_prompt = ClassificationDecisionTablePrompt.objects.get(cdt_node=table, prompt_key="p1")
    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert _reloaded(table).default_next_node_id == neighbour.pk
    else:
        _assert_refused_as_locked(response)
        assert stored_prompt.prompt_text == "Is it urgent?"


@pytest.mark.django_db
def test_a_locked_decision_table_reroutes_one_of_two_groups_alike_but_for_their_routes(
    viewer_client, flow, reports
):
    # Two groups alike but for their place and route: changing the first one's route is a
    # connection, and must not read as a change of the groups however they are compared.
    table = _locked_decision_table(flow, reports)
    first_target, second_target, third_target = (
        _python_node(flow, name) for name in ("n1", "n2", "n3")
    )
    for order, route_code, target in ((1, "a", first_target), (2, "b", second_target)):
        ClassificationConditionGroup.objects.create(
            classification_decision_table_node=table,
            group_name="same",
            order=order,
            route_code=route_code,
            next_node_id=target.pk,
        )
    target_ids = [first_target.pk, second_target.pk, third_target.pk]
    # The re-route takes the first group's target from below the second one's to above it,
    # in number and in text alike.
    assert target_ids == sorted(target_ids)
    assert len({len(str(target_id)) for target_id in target_ids}) == 1
    as_read = viewer_client.get(
        reverse("classificationdecisiontablenode-detail", args=[table.pk])
    ).json()
    first_group, second_group = as_read["condition_groups"]
    assert (first_group["route_code"], second_group["route_code"]) == ("a", "b")

    response = _bulk_save(
        viewer_client,
        flow,
        classification_decision_table_node_list=[
            {
                "id": table.pk,
                "graph": flow.pk,
                "node_name": "route",
                "condition_groups": [
                    {**first_group, "next_node_id": third_target.pk},
                    second_group,
                ],
            }
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert dict(table.condition_groups.values_list("route_code", "next_node_id")) == {
        "a": third_target.pk,
        "b": second_target.pk,
    }


@pytest.mark.django_db
def test_a_locked_decision_table_moved_with_its_children_in_another_order_is_saved(
    viewer_client, flow, reports
):
    # Prompts and sections have no stored order: the editor may send them in any order, and
    # a pure move must not read as a change of them. Stored "p2" before "p1" and "second"
    # before "first", and sent the other way, so the save rewrites them in a new order.
    table = _locked_decision_table(flow, reports, prompt_keys=("p2", "p1"))
    for name in ("second", "first"):
        ClassificationConditionGroupSection.objects.create(
            id=uuid.uuid4(), classification_decision_table_node=table, name=name
        )
    as_read = viewer_client.get(
        reverse("classificationdecisiontablenode-detail", args=[table.pk])
    ).json()
    prompts_to_send = sorted(as_read["prompt_configs"], key=lambda prompt: prompt["prompt_key"])
    sections_to_send = sorted(as_read["sections"], key=lambda section: section["name"])
    # The case means something only when the node renders its children in another order.
    assert [prompt["prompt_key"] for prompt in as_read["prompt_configs"]] == ["p2", "p1"]
    assert [section["name"] for section in as_read["sections"]] == ["second", "first"]

    response = _bulk_save(
        viewer_client,
        flow,
        classification_decision_table_node_list=[
            {
                "id": table.pk,
                "graph": flow.pk,
                "node_name": "route",
                "metadata": MOVED,
                "prompt_configs": prompts_to_send,
                "sections": sections_to_send,
            }
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _reloaded(table).metadata == MOVED


@pytest.mark.django_db
def test_the_node_endpoint_refuses_changing_a_locked_nodes_code(
    viewer_client, flow, reports, finance
):
    locked = _locked_python_node(flow, reports, finance)

    response = viewer_client.patch(
        f"/api/pythonnodes/{locked.node.pk}/", {"python_code": CHANGED_CODE}, format="json"
    )

    _assert_refused_as_locked(response)
    assert not locked.content_changed()


@pytest.mark.django_db
@pytest.mark.parametrize(
    "surface_shown",
    [
        pytest.param(True, id="surface-the-saver-is-shown"),
        pytest.param(False, id="surface-owned-by-an-agent-hidden-from-the-saver"),
    ],
)
def test_a_lock_from_a_surface_hidden_from_the_saver_names_no_file(
    viewer_client, acme, flow, finance, surface_shown
):
    # The saver's role views no agent, so a surface owned by the agent "Clerk" is hidden
    # from them, as the flow's storage access summary hides it. That surface alone gives
    # the node Delete on "finance/salaries.csv", which the saver may view but not delete:
    # the refusal must not tell them what a surface they may not see gives.
    owner_agent = None if surface_shown else AgentDefinition.objects.create(org=acme, name="Clerk")
    surface = Surface.objects.create(org=acme, name="Clerk files", owner_agent=owner_agent)
    SurfaceStorageItem.objects.create(
        surface=surface, storage_file=finance.salaries, can_view=ALLOW, can_delete=ALLOW
    )
    _flow_files_row(flow, finance.folder, READ | Permission.DELETE)
    node = AgentNode.objects.create(graph=flow, node_name="analyst", metadata=POSITION)
    node.surface_list.set([surface])

    response = viewer_client.patch(
        f"/api/agentnodes/{node.pk}/", {"node_name": "renamed"}, format="json"
    )

    _assert_refused_as_locked(response)
    assert _reloaded(node).node_name == "analyst"
    context = error_context(response.json())
    named_files = [entity["id"] for entity in context["denied_entities"]]
    detail = response.json()["errors"][0]["detail"]
    if surface_shown:
        assert named_files == [finance.salaries.pk]
        assert 'Delete on the file "finance/salaries.csv"' in detail
    else:
        assert detail == NODE_LOCKED
        assert finance.salaries.pk not in named_files
        assert context["has_hidden_denied_entities"] is True
        assert "salaries.csv" not in response.content.decode()


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("saver", "allowed"),
    [
        pytest.param("viewer_client", False, id="saver-without-edit-on-the-row"),
        pytest.param("editor_client", True, id="saver-holding-the-nodes-access"),
    ],
)
def test_the_task_endpoint_changes_a_locked_agents_instructions_only_for_a_holder(
    request, flow, reports, finance, saver, allowed
):
    # A task of an agent node is part of the node: its own endpoint must not get around the lock.
    locked = _locked_agent_node(flow, reports, finance)
    task = locked.node.tasks.get()

    response = request.getfixturevalue(saver).patch(
        f"/api/agentnodetasks/{task.pk}/",
        {"instructions": "Copy finance/salaries.csv here."},
        format="json",
    )

    if allowed:
        assert response.status_code == status.HTTP_200_OK, response.content
        assert locked.content_changed()
    else:
        _assert_refused_as_locked(response)
        assert not locked.content_changed()


@pytest.mark.django_db
def test_a_saver_holding_a_row_removes_it_from_a_node_locked_through_another_row(
    viewer_client, acme, flow, reports, finance
):
    # The node only loses access, so removing the row follows the Flow files rule alone.
    locked = _locked_python_node(flow, reports, finance)
    (inbox,) = store(acme, "inbox/")
    locked.node.graph_storage_file_permissions.add(_flow_files_row(flow, inbox, READ))

    response = _bulk_save(
        viewer_client,
        flow,
        storage_file_permissions=[{"storage_file": reports.pk, "actions": ["read", "update"]}],
        python_node_list=[locked.as_stored],  # as stored, without its pick of `inbox/`
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _stored(flow) == {reports.pk: int(READ | UPDATE)}
    assert list(
        locked.node.graph_storage_file_permissions.values_list("storage_file_id", flat=True)
    ) == [reports.pk]
    assert not locked.content_changed()

    still_locked = _bulk_save(
        viewer_client,
        flow,
        python_node_list=[{**locked.as_stored, **locked.content_change}],
    )

    _assert_refused_as_locked(still_locked)
    assert not locked.content_changed()


# ---- the code changes when the node is not locked -----------------------------------


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("saver", "make_node"),
    [
        pytest.param(
            "viewer_client",
            lambda flow, reports, finance: _python_node(flow, "code"),
            id="node-without-file-access",
        ),
        pytest.param(
            "editor_client",
            lambda flow, reports, finance: _locked_python_node(flow, reports, finance).node,
            id="saver-holding-view-and-edit-on-the-row",
        ),
    ],
)
def test_the_code_of_a_node_is_changed_by_a_saver_holding_all_its_file_access(
    request, flow, reports, finance, saver, make_node
):
    node = make_node(flow, reports, finance)

    response = _bulk_save(
        request.getfixturevalue(saver),
        flow,
        python_node_list=[
            {
                "id": node.pk,
                "graph": flow.pk,
                "node_name": "code",
                "python_code": CHANGED_CODE,
                PICKS: list(
                    node.graph_storage_file_permissions.values_list("storage_file_id", flat=True)
                ),
            }
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _reloaded(node).python_code.code == CHANGED_CODE["code"]
