"""Who may see, restore and purge binned flow versions, through the API.

The flow-version bin uses the Flows permissions: seeing it needs flows:read, restoring
flows:create. Restoring a version whose flow is in the bin makes a new flow from it, which
needs flows:use when the version's snapshot holds a trigger node (per item in a bulk
restore). Purging is for a superadmin only. Another org's version is not found.

Members are logged in with a JWT, the way the page calls the API: purges refuse every API
key before the superadmin check, so only a session reaches the check these tests pin.
Every refusal is asserted by its status and `code`, never its message.
"""

import uuid
from collections.abc import Iterator

import pytest

from fixtures.ui import NODE_SPACING
from helpers.api import BASE_URL, ApiClient, assert_error
from helpers.bootstrap import EMAIL_DOMAIN, FULL_CRUD, new_password, unique_suffix
from helpers.flow_versions import (
    FLOW_VERSIONS_BIN_URL,
    bin_flow,
    bin_version,
    binned_version_ids,
    live_flows_named,
    save_version,
)
from helpers.flows import CreatedFlow, create_flow
from helpers.payloads import start_end_flow_save_payload
from helpers.redaction import protect

TRIGGER_NODES_NEED_USE = "flow_with_trigger_nodes_requires_use_permission"


def member_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int, permissions: list[dict]
) -> ApiClient:
    """A JWT client of a fresh user whose custom role in the org holds exactly `permissions`.

    Logs in once: login is throttled per IP + email.
    """
    suffix = unique_suffix()
    role = superadmin_client.post(
        "/api/admin/roles/",
        json={"org_id": org_id, "name": f"E2E bin member {suffix}", "permissions": permissions},
        expect=201,
    ).json()
    email = f"e2e-bin-member-{suffix}@{EMAIL_DOMAIN}"
    password = new_password()
    superadmin_client.post(
        "/api/admin/users/",
        json={"email": email, "password": password, "organization_id": org_id, "role_id": role["id"]},
        expect=201,
    )
    login = protect(anonymous_client.post("/api/auth/login/", json={"email": email, "password": password}).json())
    client = ApiClient.with_jwt(BASE_URL, login["access"], org_id)
    del login
    return client


@pytest.fixture(scope="module")
def member_without_flows_read(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    client = member_client(
        superadmin_client, anonymous_client, org_id, [{"resource_type": "agents", "actions": ["read"]}]
    )
    yield client
    client.close()


@pytest.fixture(scope="module")
def flows_reader(superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int) -> Iterator[ApiClient]:
    client = member_client(
        superadmin_client, anonymous_client, org_id, [{"resource_type": "flows", "actions": ["read"]}]
    )
    yield client
    client.close()


@pytest.fixture(scope="module")
def flows_editor_without_use(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
) -> Iterator[ApiClient]:
    """Every flows action but `use`: may restore from the bin, may not bring trigger nodes back."""
    client = member_client(
        superadmin_client, anonymous_client, org_id, [{"resource_type": "flows", "actions": FULL_CRUD}]
    )
    yield client
    client.close()


def binned_version(client: ApiClient, label: str) -> dict:
    """A version deleted from the history of a live flow; it waits in the bin."""
    flow = create_flow(client, f"e2e-{label}-flow-{unique_suffix()}", start_end_flow_save_payload)
    version = save_version(client, flow.graph_id, f"e2e-{label}-version-{unique_suffix()}")
    bin_version(client, version["id"])
    return version


def schedule_flow_save_payload(graph_id: int, save_version: int) -> dict:
    """An inactive, unconfigured schedule trigger node -> End: a trigger node that never fires."""
    schedule_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    return {
        "save_version": save_version,
        "schedule_trigger_node_list": [
            {
                "temp_id": schedule_temp_id,
                "graph": graph_id,
                "node_name": "e2e_bin_schedule",
                "is_active": False,
                "metadata": {"position": {"x": 0, "y": 0}},
            }
        ],
        "end_node_list": [
            {
                "temp_id": end_temp_id,
                "graph": graph_id,
                "output_map": {},
                "metadata": {"position": {"x": NODE_SPACING, "y": 0}},
            }
        ],
        "edge_list": [{"graph": graph_id, "start_temp_id": schedule_temp_id, "end_temp_id": end_temp_id}],
    }


@pytest.fixture
def trigger_flow_version(user_client: ApiClient) -> tuple[CreatedFlow, dict]:
    """A version holding a schedule trigger node, binned with its flow.

    Made with the test user's key: saving a trigger node needs flows:use.
    """
    flow = create_flow(user_client, f"e2e-bin-trigger-flow-{unique_suffix()}", schedule_flow_save_payload)
    version = save_version(user_client, flow.graph_id, f"e2e-bin-trigger-version-{unique_suffix()}")
    bin_flow(user_client, flow.graph_id)
    return flow, version


def restore(client: ApiClient, version_id: int):
    return client.post(f"{FLOW_VERSIONS_BIN_URL}{version_id}/restore/", expect=None)


def bulk_restore(client: ApiClient, version_ids: list[int]):
    return client.post(f"{FLOW_VERSIONS_BIN_URL}recycle-bin/restore/", json={"ids": version_ids}, expect=None)


def restore_one_in_bulk(client: ApiClient, version_id: int):
    return bulk_restore(client, [version_id])


def test_member_without_flows_read_cannot_list_the_bin(member_without_flows_read: ApiClient) -> None:
    response = member_without_flows_read.get(f"{FLOW_VERSIONS_BIN_URL}recycle-bin/", expect=None)
    assert_error(response, 403, "permission_denied")


@pytest.mark.parametrize("restore_call", [restore, restore_one_in_bulk], ids=["restore", "bulk-restore"])
def test_flows_reader_lists_but_cannot_restore(flows_reader: ApiClient, user_client: ApiClient, restore_call) -> None:
    version = binned_version(user_client, "bin-reader")

    assert binned_version_ids(flows_reader, version["name"]) == {version["id"]}
    assert_error(restore_call(flows_reader, version["id"]), 403, "permission_denied")
    assert binned_version_ids(user_client, version["name"]) == {version["id"]}


def test_new_flow_from_trigger_version_needs_flows_use(
    flows_editor_without_use: ApiClient, user_client: ApiClient, trigger_flow_version: tuple[CreatedFlow, dict]
) -> None:
    flow, version = trigger_flow_version

    assert_error(restore(flows_editor_without_use, version["id"]), 403, TRIGGER_NODES_NEED_USE)

    assert binned_version_ids(user_client, version["name"]) == {version["id"]}
    assert live_flows_named(user_client, f"{flow.created['name']} from ") == []


def test_bulk_restore_fails_only_the_trigger_version_without_flows_use(
    flows_editor_without_use: ApiClient, user_client: ApiClient, trigger_flow_version: tuple[CreatedFlow, dict]
) -> None:
    flow, trigger_version = trigger_flow_version
    plain_version = binned_version(user_client, "bin-plain")

    response = bulk_restore(flows_editor_without_use, [trigger_version["id"], plain_version["id"]])
    assert response.status_code == 200, response.text
    body = response.json()

    assert [item["id"] for item in body["failed"]] == [trigger_version["id"]]
    assert [item["id"] for item in body["restored"]] == [plain_version["id"]]
    assert binned_version_ids(user_client, trigger_version["name"]) == {trigger_version["id"]}
    assert binned_version_ids(user_client, plain_version["name"]) == set()
    assert live_flows_named(user_client, f"{flow.created['name']} from ") == []


def test_another_orgs_binned_version_is_not_found(
    user_client: ApiClient, other_org_superadmin_client: ApiClient
) -> None:
    version = binned_version(other_org_superadmin_client, "bin-other-org")

    assert binned_version_ids(user_client, version["name"]) == set()
    assert_error(restore(user_client, version["id"]), 404, "not_found")
    assert binned_version_ids(other_org_superadmin_client, version["name"]) == {version["id"]}


def purge(client: ApiClient, version_id: int):
    return client.delete(f"{FLOW_VERSIONS_BIN_URL}{version_id}/purge/", expect=None)


def purge_one_in_bulk(client: ApiClient, version_id: int):
    return client.post(f"{FLOW_VERSIONS_BIN_URL}recycle-bin/purge/", json={"ids": [version_id]}, expect=None)


@pytest.mark.parametrize("purge_call", [purge, purge_one_in_bulk], ids=["purge", "bulk-purge"])
def test_only_a_superadmin_purges(
    flows_editor_without_use: ApiClient, superadmin_client: ApiClient, user_client: ApiClient, purge_call
) -> None:
    version = binned_version(user_client, "bin-purge")

    # A member holding flows:delete is still refused: purging can't be undone.
    assert_error(purge_call(flows_editor_without_use, version["id"]), 403, "permission_denied")
    assert binned_version_ids(user_client, version["name"]) == {version["id"]}

    purged = purge_call(superadmin_client, version["id"])
    assert purged.status_code in (200, 204), purged.text
    assert binned_version_ids(user_client, version["name"]) == set()
    assert_error(restore(user_client, version["id"]), 404, "not_found")
