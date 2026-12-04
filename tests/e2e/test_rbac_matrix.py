"""Custom role permissions across resources: read vs create, `flows:use`, `secrets:use`, API-key scope.

Roles are data, not code: each resource type has its own `read` and `create` bits and the API
must honour them everywhere, not only on flows. The matrix (helpers/rbac_matrix.py) lists every
resource type with a CRUD API; the same three checks run on each row:

- a role with only `read` lists it (200) and is refused a create (403 `permission_denied`);
- a role with `read`, `create` and `update` creates it (201).

On top of that, the two special actions that change what a run can do:

- `flows:use` runs a flow and writes trigger nodes (webhook, Telegram, schedule), which start
  runs on their own. Without it a run is refused (403 `permission_denied`) and so is saving a
  trigger node (403 `trigger_nodes_require_use_permission`).
- `secrets:use` lets a user point an LLM config at a secret. Without it a config bound to a
  secret is refused with a 400 naming `api_key_secret_id`.

Last, a personal API key belongs to one organization: the org-admin key list shows that org's
keys only.
"""

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from helpers.accounts import create_account, create_role, jwt_client, login
from helpers.api import ApiClient, assert_error, page_results
from helpers.bootstrap import Bootstrap, unique_suffix
from helpers.flows import assert_session_ended, run_flow_and_wait
from helpers.rbac_matrix import MATRIX_RESOURCES, MatrixResource
from helpers.redaction import protect, register_secret

RUN_TIMEOUT_SECONDS = 120
# Far enough ahead that a saved schedule never fires during the run.
SCHEDULE_START_DELAY = timedelta(days=1)
NODE_SPACING = 400

resource_ids = [resource.resource_type for resource in MATRIX_RESOURCES]


@pytest.mark.parametrize("resource", MATRIX_RESOURCES, ids=resource_ids)
def test_read_only_role_can_list(reader_client: ApiClient, resource: MatrixResource) -> None:
    reader_client.get(resource.list_path)


@pytest.mark.parametrize("resource", MATRIX_RESOURCES, ids=resource_ids)
def test_read_only_role_cannot_create(
    reader_client: ApiClient, resource: MatrixResource, mock_llm_model: dict
) -> None:
    response = reader_client.post(
        resource.create_path, json=resource.build_create_payload(mock_llm_model["id"]), expect=None
    )
    assert_error(response, 403, "permission_denied")


@pytest.mark.parametrize("resource", MATRIX_RESOURCES, ids=resource_ids)
def test_create_role_can_create(
    builder_client: ApiClient, resource: MatrixResource, mock_llm_model: dict
) -> None:
    builder_client.post(
        resource.create_path, json=resource.build_create_payload(mock_llm_model["id"]), expect=201
    )


# flows:use


def scheduled_flow_payload(graph_id: int, save_version: int) -> dict:
    """Bulk-save body with one active schedule trigger node (the flow's entrypoint) and an End node."""
    schedule_temp_id = str(uuid.uuid4())
    end_temp_id = str(uuid.uuid4())
    start = datetime.now(UTC) + SCHEDULE_START_DELAY
    return {
        "save_version": save_version,
        "schedule_trigger_node_list": [
            {
                "temp_id": schedule_temp_id,
                "graph": graph_id,
                "node_name": "e2e_schedule",
                "is_active": True,
                "metadata": {"position": {"x": 0, "y": 0}},
                "schedule": {
                    "run_mode": "repeat",
                    "timezone": "UTC",
                    "start_date_time": start.isoformat(),
                    "interval": {"every": 3600, "unit": "seconds"},
                    "end": {"type": "after_n_runs", "max_runs": 1},
                },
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


def create_empty_flow(client: ApiClient) -> dict:
    return client.post(
        "/api/graphs/", json={"name": f"e2e-use-flow-{unique_suffix()}", "time_to_live": 600}, expect=201
    ).json()


def test_running_a_flow_needs_flows_use(builder_client: ApiClient, own_org_graph: dict) -> None:
    response = builder_client.post(
        "/api/run-session/", json={"graph_id": own_org_graph["id"], "variables": {}}, expect=None
    )
    assert_error(response, 403, "permission_denied")


def test_running_a_flow_with_flows_use_works(user_client: ApiClient, own_org_graph: dict) -> None:
    run = run_flow_and_wait(user_client, own_org_graph["id"], {}, RUN_TIMEOUT_SECONDS)
    assert_session_ended(user_client, run.session_id, run.status)


def test_saving_a_trigger_node_needs_flows_use(builder_client: ApiClient) -> None:
    graph = create_empty_flow(builder_client)
    response = builder_client.post(
        f"/api/graphs/{graph['id']}/save/",
        json=scheduled_flow_payload(graph["id"], graph["save_version"]),
        expect=None,
    )
    assert_error(response, 403, "trigger_nodes_require_use_permission")
    # Nothing was written.
    assert builder_client.get(f"/api/graphs/{graph['id']}/").json()["schedule_trigger_node_list"] == []


def test_saving_a_trigger_node_with_flows_use_works(user_client: ApiClient) -> None:
    graph = create_empty_flow(user_client)
    saved = user_client.post(
        f"/api/graphs/{graph['id']}/save/", json=scheduled_flow_payload(graph["id"], graph["save_version"])
    ).json()
    assert len(saved["schedule_trigger_node_list"]) == 1, saved


# secrets:use


@pytest.fixture(scope="module")
def bound_secret_id(superadmin_client: ApiClient) -> int:
    """A secret in the bootstrap organization, created by the superadmin."""
    return superadmin_client.post(
        "/api/secrets/",
        json={"name": f"e2e-use-secret-{unique_suffix()}", "value": register_secret(f"use-{uuid.uuid4()}")},
        expect=201,
    ).json()["id"]


def llm_config_body(model_id: int, secret_id: int | None = None) -> dict:
    body: dict = {"custom_name": f"e2e-use-llm-{unique_suffix()}", "model": model_id}
    if secret_id is not None:
        body["api_key_secret_id"] = secret_id
    return body


def assert_secret_use_refused(response, field: str = "api_key_secret_id") -> None:
    envelope = assert_error(response, 400, "invalid")
    assert field in envelope["message"], envelope


def test_llm_config_bound_to_a_secret_needs_secrets_use_on_create(
    builder_client: ApiClient, mock_llm_model: dict, bound_secret_id: int
) -> None:
    body = llm_config_body(mock_llm_model["id"], bound_secret_id)
    assert_secret_use_refused(builder_client.post("/api/llm-configs/", json=body, expect=None))
    configs = page_results(
        builder_client.get("/api/llm-configs/", params={"limit": 1000, "custom_name": body["custom_name"]}).json()
    )
    assert body["custom_name"] not in {config["custom_name"] for config in configs}


def test_llm_config_bound_to_a_secret_needs_secrets_use_on_update(
    builder_client: ApiClient, mock_llm_model: dict, bound_secret_id: int
) -> None:
    # Without a secret the config is an ordinary write the role may make.
    config = builder_client.post("/api/llm-configs/", json=llm_config_body(mock_llm_model["id"]), expect=201).json()
    refused = builder_client.patch(
        f"/api/llm-configs/{config['id']}/", json={"api_key_secret_id": bound_secret_id}, expect=None
    )
    assert_secret_use_refused(refused)
    assert builder_client.get(f"/api/llm-configs/{config['id']}/").json()["api_key_secret_id"] is None


def test_llm_config_bound_to_a_secret_works_with_secrets_use(
    user_client: ApiClient, mock_llm_model: dict, bound_secret_id: int
) -> None:
    created = user_client.post(
        "/api/llm-configs/", json=llm_config_body(mock_llm_model["id"], bound_secret_id), expect=201
    ).json()
    assert created["api_key_secret_id"] == bound_secret_id

    unbound = user_client.post("/api/llm-configs/", json=llm_config_body(mock_llm_model["id"]), expect=201).json()
    updated = user_client.patch(
        f"/api/llm-configs/{unbound['id']}/", json={"api_key_secret_id": bound_secret_id}
    ).json()
    assert updated["api_key_secret_id"] == bound_secret_id


# Personal API keys are scoped to one organization.


@pytest.fixture(scope="module")
def key_admin_client(
    superadmin_client: ApiClient, anonymous_client: ApiClient, org_id: int
):
    """JWT client of a member of the bootstrap org whose role reads and deletes API keys there."""
    role_id = create_role(
        superadmin_client, org_id, "E2E Key Admin", [{"resource_type": "api_keys", "actions": ["read", "delete"]}]
    )
    account = create_account(superadmin_client, org_id=org_id, role_id=role_id, prefix="e2e-key-admin")
    client = jwt_client(login(anonymous_client, account))
    yield client
    client.close()


@pytest.fixture(scope="module")
def other_org_key(
    superadmin_client: ApiClient, anonymous_client: ApiClient, other_org: dict, viewer_role_id: int
):
    """A key of a member of the second organization, with the member's JWT client."""
    account = create_account(
        superadmin_client, org_id=other_org["id"], role_id=viewer_role_id, prefix="e2e-org-b-member"
    )
    member = jwt_client(login(anonymous_client, account))
    key = protect(
        member.post(
            "/api/profile/api-keys/",
            json={"name": "e2e-org-b", "expires_in_days": 1, "org_id": other_org["id"]},
            expect=201,
        ).json()
    )
    yield member, key
    member.close()


def test_org_admin_key_list_shows_only_its_orgs_keys(
    key_admin_client: ApiClient, other_org_key, bootstrap: Bootstrap, org_id: int
) -> None:
    _member, other_key = other_org_key
    keys = page_results(key_admin_client.get("/api/admin/api-keys/", params={"page_size": 200}).json())
    key_ids = {key["id"] for key in keys}
    # The bootstrap user's key (org A) is listed; the key of the member of org B is not.
    assert bootstrap.steps["api_key"].body["id"] in key_ids
    assert other_key["id"] not in key_ids
    assert {key["org_id"] for key in keys} == {org_id}


def test_org_admin_cannot_list_another_orgs_keys(key_admin_client: ApiClient, other_org: dict) -> None:
    response = key_admin_client.get("/api/admin/api-keys/", params={"org_ids": other_org["id"]}, expect=None)
    assert_error(response, 403, "permission_denied")


def test_org_admin_cannot_delete_another_orgs_key(key_admin_client: ApiClient, other_org_key) -> None:
    member, other_key = other_org_key
    response = key_admin_client.delete(f"/api/admin/api-keys/{other_key['id']}/", expect=None)
    assert_error(response, 404, "api_key_not_found")
    own_keys = member.get("/api/profile/api-keys/").json()
    [still_there] = [key for key in own_keys if key["id"] == other_key["id"]]
    assert still_there["revoked_at"] is None


def test_member_cannot_mint_a_key_for_an_org_they_are_not_in(other_org_key, org_id: int) -> None:
    member, _other_key = other_org_key
    response = member.post(
        "/api/profile/api-keys/", json={"name": "e2e-wrong-org", "expires_in_days": 1, "org_id": org_id}, expect=None
    )
    assert_error(response, 403, "org_membership_required")
