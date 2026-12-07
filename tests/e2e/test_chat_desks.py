"""Chat desks (bindings) through the operator API: create, read, update, pause, resume, delete.

Opt-in (`run_e2e.py --with-chat`, marker `chat`). A desk binds a flow to the chat widget. The
operator API (`/chat/operator/v1/bindings`) is org-scoped: a desk of another organization is
`404 not_found`, and a flow of another organization cannot be bound (`400 unknown_flow`).

Active and inactive: a desk has no `is_active` field to patch; `pause` switches it off and
`resume` back on, and only after the flow passes the chat contract again. A paused desk refuses
new visitor conversations with `410 binding_inactive` (`gate_active` in the chat service).
A desk whose flow breaks the contract is created paused, with the reasons in `contract_errors`.
"""

import uuid

import pytest

from helpers.api import ApiClient
from helpers.bootstrap import unique_suffix
from helpers.chat import OPERATOR_API, PUBLIC_API, VISITOR_ORIGIN, Desk, assert_chat_error, create_desk
from helpers.flows import CreatedFlow

# Every test skips unless the stack runs the chat service, also those that need no other chat fixture.
pytestmark = [pytest.mark.chat, pytest.mark.usefixtures("chat_enabled")]

BINDINGS = f"{OPERATOR_API}/bindings"
UNKNOWN_GRAPH_ID = 2_000_000_000


@pytest.fixture
def own_desk(superadmin_client: ApiClient, echo_flow: CreatedFlow) -> Desk:
    """A fresh desk for a test that changes or deletes it."""
    return create_desk(
        superadmin_client,
        echo_flow.graph_id,
        bot_display_name=f"Bot {unique_suffix()}",
        operator_display_name=f"Agent {unique_suffix()}",
    )


def test_desk_is_created_active_for_a_flow_that_meets_the_contract(
    superadmin_client: ApiClient, echo_flow: CreatedFlow
) -> None:
    name = f"e2e-desk-{unique_suffix()}"
    created = create_desk(
        superadmin_client,
        echo_flow.graph_id,
        name=name,
        bot_display_name="Echo Bot",
        operator_display_name="Echo Human",
    ).binding

    assert created["name"] == name
    assert created["graph_id"] == echo_flow.graph_id
    assert created["is_active"] is True
    assert created["contract_errors"] == []
    assert created["broken_reason"] is None
    assert created["allowed_origins"] == [VISITOR_ORIGIN]
    assert (created["bot_display_name"], created["operator_display_name"]) == ("Echo Bot", "Echo Human")
    assert created["public_key"]

    contract = superadmin_client.get(f"{BINDINGS}/contract", params={"graph_id": echo_flow.graph_id}).json()
    assert contract["contract_errors"] == [], contract
    superadmin_client.delete(f"{BINDINGS}/{created['id']}", expect=204)


def test_desk_is_read_by_id_and_listed(superadmin_client: ApiClient, own_desk: Desk) -> None:
    binding = own_desk.binding

    read = superadmin_client.get(f"{BINDINGS}/{binding['id']}").json()
    assert read["id"] == binding["id"]
    assert read["name"] == binding["name"]
    assert read["public_key"] == binding["public_key"]
    listed = {item["id"]: item for item in superadmin_client.get(BINDINGS).json()}
    assert binding["id"] in listed
    assert listed[binding["id"]]["name"] == binding["name"]
    superadmin_client.delete(f"{BINDINGS}/{binding['id']}", expect=204)


def test_desk_update_changes_name_origins_and_display_names(superadmin_client: ApiClient, own_desk: Desk) -> None:
    binding_id = own_desk.binding["id"]
    changes = {
        "name": f"e2e-renamed-{unique_suffix()}",
        "allowed_origins": [VISITOR_ORIGIN, "http://second.example"],
        "bot_display_name": "Renamed Bot",
        "operator_display_name": "Renamed Human",
    }

    patched = superadmin_client.patch(f"{BINDINGS}/{binding_id}", json=changes, expect=200).json()
    read = superadmin_client.get(f"{BINDINGS}/{binding_id}").json()

    for body in (patched, read):
        for field, value in changes.items():
            assert body[field] == value, (field, body)
        # A change that is not asked for stays.
        assert body["graph_id"] == own_desk.binding["graph_id"]
        assert body["is_active"] is True
    assert read["updated_at"] >= own_desk.binding["updated_at"]
    superadmin_client.delete(f"{BINDINGS}/{binding_id}", expect=204)


def test_paused_desk_refuses_new_visitor_conversations_until_resumed(
    superadmin_client: ApiClient, visitor_client: ApiClient, own_desk: Desk
) -> None:
    binding_id = own_desk.binding["id"]
    visitor_client.post(f"{PUBLIC_API}/conversations", json={"public_key": own_desk.public_key}, expect=201)

    paused = superadmin_client.post(f"{BINDINGS}/{binding_id}/pause", expect=200).json()
    assert paused["is_active"] is False
    assert superadmin_client.get(f"{BINDINGS}/{binding_id}").json()["is_active"] is False
    refused = visitor_client.post(
        f"{PUBLIC_API}/conversations", json={"public_key": own_desk.public_key}, expect=None
    )
    assert_chat_error(refused, 410, "binding_inactive")

    resumed = superadmin_client.post(f"{BINDINGS}/{binding_id}/resume", expect=200).json()
    assert resumed["is_active"] is True
    visitor_client.post(f"{PUBLIC_API}/conversations", json={"public_key": own_desk.public_key}, expect=201)
    superadmin_client.delete(f"{BINDINGS}/{binding_id}", expect=204)


def test_deleted_desk_is_gone_for_operators_and_visitors(
    superadmin_client: ApiClient, visitor_client: ApiClient, own_desk: Desk
) -> None:
    binding_id = own_desk.binding["id"]

    superadmin_client.delete(f"{BINDINGS}/{binding_id}", expect=204)

    assert_chat_error(superadmin_client.get(f"{BINDINGS}/{binding_id}", expect=None), 404, "not_found")
    assert binding_id not in {item["id"] for item in superadmin_client.get(BINDINGS).json()}
    assert_chat_error(superadmin_client.delete(f"{BINDINGS}/{binding_id}", expect=None), 404, "not_found")
    refused = visitor_client.post(
        f"{PUBLIC_API}/conversations", json={"public_key": own_desk.public_key}, expect=None
    )
    assert_chat_error(refused, 404, "not_found")


def test_flow_that_breaks_the_contract_gives_a_paused_desk(
    superadmin_client: ApiClient, own_org_graph: dict
) -> None:
    # Start -> End with no `user_message`, `chat_history` or `reply`: not a chat flow.
    contract = superadmin_client.get(f"{BINDINGS}/contract", params={"graph_id": own_org_graph["id"]}).json()
    assert contract["contract_errors"], contract

    desk = create_desk(superadmin_client, own_org_graph["id"]).binding

    assert desk["is_active"] is False
    assert desk["contract_errors"] == contract["contract_errors"]
    refused = superadmin_client.post(f"{BINDINGS}/{desk['id']}/resume", expect=None)
    assert_chat_error(refused, 400, "contract_failed")
    assert superadmin_client.get(f"{BINDINGS}/{desk['id']}").json()["is_active"] is False
    superadmin_client.delete(f"{BINDINGS}/{desk['id']}", expect=204)


def test_desk_cannot_bind_an_unknown_flow(superadmin_client: ApiClient) -> None:
    refused = superadmin_client.post(
        BINDINGS, json={"name": f"e2e-desk-{unique_suffix()}", "graph_id": UNKNOWN_GRAPH_ID}, expect=None
    )
    assert_chat_error(refused, 400, "unknown_flow")


def test_desk_of_another_organization_is_not_found(
    other_org_superadmin_client: ApiClient, superadmin_client: ApiClient, own_desk: Desk
) -> None:
    binding_id = own_desk.binding["id"]

    outsider = other_org_superadmin_client
    path = f"{BINDINGS}/{binding_id}"
    assert_chat_error(outsider.get(path, expect=None), 404, "not_found")
    assert_chat_error(outsider.patch(path, json={"name": "taken-over"}, expect=None), 404, "not_found")
    assert_chat_error(outsider.post(f"{path}/pause", expect=None), 404, "not_found")
    assert_chat_error(outsider.delete(path, expect=None), 404, "not_found")
    assert binding_id not in {item["id"] for item in other_org_superadmin_client.get(BINDINGS).json()}
    # None of it changed the desk.
    untouched = superadmin_client.get(f"{BINDINGS}/{binding_id}").json()
    assert untouched["name"] == own_desk.binding["name"]
    assert untouched["is_active"] is True
    superadmin_client.delete(f"{BINDINGS}/{binding_id}", expect=204)


def test_desk_cannot_bind_a_flow_of_another_organization(
    other_org_superadmin_client: ApiClient, echo_flow: CreatedFlow
) -> None:
    refused = other_org_superadmin_client.post(
        BINDINGS, json={"name": f"e2e-desk-{uuid.uuid4().hex[:8]}", "graph_id": echo_flow.graph_id}, expect=None
    )
    assert_chat_error(refused, 400, "unknown_flow")
