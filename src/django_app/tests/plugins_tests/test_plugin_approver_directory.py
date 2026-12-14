"""A plugin service account cannot read the organization's member directory through approvals.

Approver candidates return every member's name and email, so they are for people only, even
for a plugin that may edit and run flows. A plugin that may read flows sees each approver's
id and name in the graph, never their email.
"""

import pytest

from tests.human_approval_helpers import add_human_node, flow_with_start, org_client
from tests.plugins_tests.conftest import mark_running, service_account_client

pytestmark = [pytest.mark.django_db]

FLOWS_READ_ONLY = [{"resource_type": "flows", "actions": ["read"], "reason": "Reads flows."}]


@pytest.fixture
def flow_with_approvers(acme, admin_acme, member_only):
    for user, name in ((admin_acme, "Zoe Admin"), (member_only, "Mia Member")):
        user.display_name = name
        user.save(update_fields=["display_name"])
    graph, _start = flow_with_start(acme, "Refunds")
    add_human_node(
        org_client(admin_acme, acme),
        graph,
        approver_user_ids=[admin_acme.id, member_only.id],
    )
    return graph


@pytest.fixture
def flows_reader_client(backend_plugin, service_account_platform, service_account_key, acme):
    plugin = mark_running(backend_plugin(id="flow-reader", name="Flow reader", access=FLOWS_READ_ONLY))
    return service_account_client(service_account_key(plugin, acme), acme)


@pytest.mark.parametrize("search", [None, "zoe"], ids=["no-search", "with-search"])
def test_a_plugin_that_may_edit_and_run_flows_gets_no_approver_candidates(
    weather_client, flow_with_approvers, admin_acme, search
):
    # Weather declares flows read, create, update and use.
    query = "" if search is None else f"?search={search}"

    response = weather_client.get(f"/api/graphs/{flow_with_approvers.id}/approver-candidates/{query}")

    assert response.status_code == 403, response.content
    assert admin_acme.email not in response.content.decode()


def test_a_plugin_that_reads_a_flow_sees_approver_names_without_emails(
    flows_reader_client, flow_with_approvers, admin_acme, member_only
):
    response = flows_reader_client.get(f"/api/graphs/{flow_with_approvers.id}/")

    assert response.status_code == 200, response.content
    (node,) = response.data["human_approval_node_list"]
    assert sorted(node["approvers"], key=lambda approver: approver["id"]) == sorted(
        [
            {"id": admin_acme.id, "name": "Zoe Admin"},
            {"id": member_only.id, "name": "Mia Member"},
        ],
        key=lambda approver: approver["id"],
    )
