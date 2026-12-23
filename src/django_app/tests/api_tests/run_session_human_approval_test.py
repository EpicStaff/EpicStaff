"""Running a flow with a Human approval node: what crew receives, and the inline-subflow refusal."""

import json

import pytest

from rbac.models import OrganizationUser
from tables.models import Session, SubGraphNode
from tests.human_approval_helpers import (
    MESSAGE,
    OPTIONS,
    TEXT_FORM,
    add_human_node,
    choices_form,
    connect,
    flow_with_start,
    org_client,
    published_session_payloads,
    python_node,
)
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

INLINE_REFUSAL = "A Human approval node cannot run inside an inline subflow."


@pytest.fixture
def editor(admin_acme, acme):
    return org_client(admin_acme, acme)


@pytest.fixture
def run(django_capture_on_commit_callbacks):
    """Start `graph` over the API; crew hears of it once the request's transaction commits."""

    def start(client, graph):
        with django_capture_on_commit_callbacks(execute=True):
            return client.post(
                "/api/run-session/", {"graph_id": graph.id, "variables": {}}, format="json"
            )

    return start


@pytest.mark.django_db
def test_inline_subflow_with_a_human_node_errors_the_session_and_publishes_nothing(
    editor, run, acme, admin_acme, redis_client_mock
):
    child, child_start = flow_with_start(acme, "Approval child")
    human_node = add_human_node(editor, child, approver_user_ids=[admin_acme.id])
    connect(child, child_start.id, human_node["id"])
    parent, parent_start = flow_with_start(acme, "Parent")
    # Written past the save guard, as a row from before it existed would be.
    subflow_node = SubGraphNode.objects.create(
        graph=parent, subgraph=child, node_name="Run child", node_number=1, separate_session=False
    )
    connect(parent, parent_start.id, subflow_node.id)

    run(editor, parent)

    session = Session.objects.get(graph=parent)
    assert session.status == Session.SessionStatus.ERROR
    assert INLINE_REFUSAL in session.status_data["reason"]
    assert published_session_payloads(redis_client_mock) == []


@pytest.mark.django_db
def test_crew_receives_the_node_with_runtime_route_names_and_no_approvers(
    editor, run, acme, admin_acme, redis_client_mock, org_storage
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    tell_customer = python_node(graph, "Tell the customer", 3)
    human_node = add_human_node(
        editor,
        graph,
        approver_user_ids=[admin_acme.id],
        approved_next_node_id=pay_out.id,
        rejected_next_node_id=tell_customer.id,
    )
    connect(graph, start.id, human_node["id"])

    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    # Crew sends it back as the pause's node_id.
    assert crew_node["id"] == human_node["id"]
    assert crew_node["message"] == MESSAGE
    assert crew_node["output_variable_path"] == "variables.approval"
    assert crew_node["approved_next_node"] == f"Pay out #2 #{pay_out.id}"
    assert crew_node["rejected_next_node"] == f"Tell the customer #3 #{tell_customer.id}"
    assert crew_node["timeout_next_node"] is None
    assert "approver_user_ids" not in crew_node
    assert admin_acme.email not in json.dumps(payload)


def _no_change(approver, acme):
    pass


def _remove_from_org(approver, acme):
    OrganizationUser.objects.filter(user=approver, org=acme).delete()


def _deactivate(approver, acme):
    approver.is_active = False
    approver.save(update_fields=["is_active"])


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("with_approver", "after_save", "expected_has_approvers"),
    [
        pytest.param(True, _no_change, True, id="active-member-approver"),
        pytest.param(False, _no_change, False, id="no-approvers"),
        pytest.param(True, _remove_from_org, False, id="only-approver-left-the-org"),
        pytest.param(True, _deactivate, False, id="only-approver-deactivated"),
    ],
)
def test_crew_is_told_whether_the_node_has_an_active_approver(
    editor,
    run,
    acme,
    member_only,
    redis_client_mock,
    org_storage,
    with_approver,
    after_save,
    expected_has_approvers,
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    human_node = add_human_node(
        editor, graph, approver_user_ids=[member_only.id] if with_approver else []
    )
    connect(graph, start.id, human_node["id"])
    after_save(member_only, acme)

    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    assert crew_node["has_approvers"] is expected_has_approvers


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("form", "expected_form"),
    [
        pytest.param(
            choices_form(allow_multiple=True, allow_other=True),
            {
                "response_type": "choices",
                "choices": OPTIONS,
                "allow_multiple_choices": True,
                "allow_other_answer": True,
            },
            id="choices",
        ),
        pytest.param(
            TEXT_FORM,
            {
                "response_type": "text",
                "choices": [],
                "allow_multiple_choices": False,
                "allow_other_answer": False,
            },
            id="text",
        ),
    ],
)
def test_crew_receives_the_form_and_the_answered_route_by_runtime_name(
    editor, run, acme, admin_acme, redis_client_mock, org_storage, form, expected_form
):
    org_storage(acme)
    graph, start = flow_with_start(acme, "Refunds")
    pay_out = python_node(graph, "Pay out", 2)
    human_node = add_human_node(
        editor,
        graph,
        approver_user_ids=[admin_acme.id],
        answered_next_node_id=pay_out.id,
        **form,
    )
    connect(graph, start.id, human_node["id"])

    response = run(editor, graph)

    assert response.status_code == 201, response.content
    (payload,) = published_session_payloads(redis_client_mock)
    (crew_node,) = payload["graph"]["human_approval_node_list"]
    assert {
        field: crew_node[field]
        for field in (
            "response_type",
            "choices",
            "allow_multiple_choices",
            "allow_other_answer",
            "answered_next_node",
            "approved_next_node",
            "rejected_next_node",
        )
    } == {
        **expected_form,
        "answered_next_node": f"Pay out #2 #{pay_out.id}",
        "approved_next_node": None,
        "rejected_next_node": None,
    }
