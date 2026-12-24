"""A flow with a Human approval node can run as a subflow only in its own session.

An inline subflow shares its parent's run, which cannot pause and wait, so every save
that would make such a flow run inline is refused under the node that causes it.
"""

import pytest
from rest_framework import status

from tables.models import SubGraphNode
from tests.human_approval_helpers import (
    add_human_node,
    flow_with_start,
    human_node_payload,
    org_client,
    save_flow,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

GUARD_CODE = "human_node_in_inline_subflow"


@pytest.fixture
def editor(admin_acme, acme):
    return org_client(admin_acme, acme)


def _approval_child(editor, org, approver):
    child, _ = flow_with_start(org, "Approval child")
    add_human_node(editor, child, approver_user_ids=[approver.id])
    return child


def _human_node_added_to_a_flow_used_inline(editor, org, approver):
    child, _ = flow_with_start(org, "Plain child")
    parent, _ = flow_with_start(org, "Parent")
    SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="Run child", separate_session=False
    )
    return child, {
        "human_approval_node_list": [human_node_payload(child, approver_user_ids=[approver.id])]
    }


def _inline_subflow_node_pointing_to_an_approval_flow(editor, org, approver):
    child = _approval_child(editor, org, approver)
    parent, _ = flow_with_start(org, "Parent")
    return parent, {
        "subgraph_node_list": [
            {"graph": parent.id, "subgraph": child.id, "node_name": "Run child", "separate_session": False}
        ]
    }


def _separate_session_turned_off(editor, org, approver):
    child = _approval_child(editor, org, approver)
    parent, _ = flow_with_start(org, "Parent")
    subflow_node = SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="Run child", separate_session=True
    )
    return parent, {
        "subgraph_node_list": [
            {
                "id": subflow_node.id,
                "graph": parent.id,
                "subgraph": child.id,
                "node_name": "Run child",
                "separate_session": False,
            }
        ]
    }


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("build_save", "refused_item"),
    [
        pytest.param(
            _human_node_added_to_a_flow_used_inline,
            "human_approval_node_list.0",
            id="human-node-added-to-a-flow-used-inline",
        ),
        pytest.param(
            _inline_subflow_node_pointing_to_an_approval_flow,
            "subgraph_node_list.0",
            id="inline-subflow-node-to-an-approval-flow",
        ),
        pytest.param(
            _separate_session_turned_off,
            "subgraph_node_list.0",
            id="separate-session-turned-off",
        ),
    ],
)
def test_a_save_that_makes_an_approval_flow_run_inline_is_refused(
    editor, acme, admin_acme, build_save, refused_item
):
    saved_graph, payload = build_save(editor, acme, admin_acme)
    saved_graph.refresh_from_db()
    save_version_before = saved_graph.save_version

    response = save_flow(editor, saved_graph, **payload)

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert [(item["attr"], item["code"]) for item in response.data["errors"]] == [
        (refused_item, GUARD_CODE)
    ]
    saved_graph.refresh_from_db()
    assert saved_graph.save_version == save_version_before


@pytest.mark.django_db
def test_a_separate_session_subflow_node_may_run_an_approval_flow(editor, acme, admin_acme):
    child = _approval_child(editor, acme, admin_acme)
    parent, _ = flow_with_start(acme, "Parent")

    response = save_flow(
        editor,
        parent,
        subgraph_node_list=[
            {"graph": parent.id, "subgraph": child.id, "node_name": "Run child", "separate_session": True}
        ],
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert SubGraphNode.objects.filter(graph=parent, subgraph=child, separate_session=True).exists()
