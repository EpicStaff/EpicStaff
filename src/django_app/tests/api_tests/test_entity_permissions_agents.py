"""Per-item permissions on agents, the realtime part of an agent and the surfaces an agent owns.

The custom role "Support" may View agents by default. The agent "Order desk" has no own
rule, so it is view-only; an own rule gives the role View, Edit and Delete on the agent
"Refund agent"; an own rule with no actions hides the agent "Payroll agent". A surface
owned by an agent follows that agent: reading needs View on it, any write Edit, and a
surface of a hidden agent answers exactly like a missing one. A shared surface keeps the
resource-type check on surfaces. The same holds for a surface in the recycle bin, and for
the chats, recordings and voice channels of an agent's realtime part.
"""

import re
from types import SimpleNamespace

import pytest

from agents.models import AgentDefinition
from agents.models.agent_models import AgentDefaultSurface, SurfacePlace
from agents.models.surface_models import Surface
from rbac.models import OrganizationUser
from rbac.models.enums import Permission, ResourceType
from realtime import views as realtime_views
from realtime.models import (
    ConversationRecording,
    RealtimeAgentChat,
    RealtimeAgentDefinition,
    RealtimeChannel,
    RealtimeSessionItem,
)
from tables.models import Graph
from tables.models.graph_models import TaskNode
from tables.services.recycle_bin.deleting import move_to_recycle_bin
from tests.entity_permission_fixtures import (
    client_of,
    denied,
    give_rule,
    make_role,
    rows_of,
    without_digits,
)
from tests.error_envelope import error_codes, error_context
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

READ, CREATE, UPDATE, DELETE = (
    Permission.READ,
    Permission.CREATE,
    Permission.UPDATE,
    Permission.DELETE,
)
EVERY_SURFACE_ACTION = int(READ | CREATE | UPDATE | DELETE)
AGENTS_URL = "/api/agent-definitions/"
REALTIME_URL = "/api/realtime-agent-definitions/"
SURFACES_URL = "/api/surfaces/"
INIT_REALTIME_URL = "/api/init-realtime/"
MISSING_ID = 999_999


@pytest.fixture
def agents(acme):
    return SimpleNamespace(
        order_desk=AgentDefinition.objects.create(name="Order desk", org=acme),
        refund_agent=AgentDefinition.objects.create(name="Refund agent", org=acme),
        payroll_agent=AgentDefinition.objects.create(name="Payroll agent", org=acme),
    )


@pytest.fixture
def support_role(acme, agents):
    role = make_role(
        acme,
        "Support",
        **{
            ResourceType.AGENTS.value: int(READ),
            ResourceType.SURFACES.value: EVERY_SURFACE_ACTION,
            ResourceType.VOICE.value: EVERY_SURFACE_ACTION,
            ResourceType.FLOWS.value: int(READ),
        },
    )
    give_rule(role, agents.refund_agent, READ | UPDATE | DELETE)
    give_rule(role, agents.payroll_agent, 0)
    return role


@pytest.fixture
def support_client(django_user_model, acme, support_role):
    user = django_user_model.objects.create_user(
        email="support@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=support_role)
    return client_of(user, acme)


# ---- the agent itself ----


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["get", "patch", "delete"])
def test_agent_hidden_item_is_404(support_client, agents, method):
    send = getattr(support_client, method)

    hidden = send(f"{AGENTS_URL}{agents.payroll_agent.id}/", {}, format="json")
    missing = send(f"{AGENTS_URL}{MISSING_ID}/", {}, format="json")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert AgentDefinition.objects.filter(pk=agents.payroll_agent.pk, name="Payroll agent").exists()


@pytest.mark.django_db
@pytest.mark.parametrize(("method", "action"), [("patch", "update"), ("delete", "delete")])
def test_agent_without_the_action_is_403(support_client, agents, method, action):
    response = getattr(support_client, method)(
        f"{AGENTS_URL}{agents.order_desk.id}/", {"name": "Renamed"}, format="json"
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(agents.order_desk, action)
    assert AgentDefinition.objects.filter(pk=agents.order_desk.pk, name="Order desk").exists()


@pytest.mark.django_db
def test_agent_with_the_action_passes(support_client, agents):
    renamed = support_client.patch(
        f"{AGENTS_URL}{agents.refund_agent.id}/", {"name": "Refunds"}, format="json"
    )
    deleted = support_client.delete(f"{AGENTS_URL}{agents.refund_agent.id}/")

    assert renamed.status_code == 200, renamed.content
    assert renamed.json()["name"] == "Refunds"
    assert deleted.status_code == 204, deleted.content
    assert not AgentDefinition.objects.filter(pk=agents.refund_agent.pk).exists()


@pytest.mark.django_db
def test_agent_list_omits_hidden(support_client, agents):
    response = support_client.get(AGENTS_URL)

    assert response.status_code == 200, response.content
    assert {row["name"]: row["entity_actions_allowed"] for row in rows_of(response)} == {
        "Order desk": ["read"],
        "Refund agent": ["read", "update", "delete"],
    }


# ---- the realtime part of an agent follows the agent ----


@pytest.fixture
def realtime_parts(agents):
    return SimpleNamespace(
        **{
            name: RealtimeAgentDefinition.objects.create(agent_definition=agent)
            for name, agent in vars(agents).items()
        }
    )


@pytest.mark.django_db
def test_realtime_part_of_a_hidden_agent_is_404(support_client, agents, realtime_parts):
    hidden = support_client.get(f"{REALTIME_URL}{agents.payroll_agent.id}/")
    missing = support_client.get(f"{REALTIME_URL}{MISSING_ID}/")
    listed = support_client.get(REALTIME_URL)

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert {row["agent_definition"] for row in rows_of(listed)} == {
        agents.order_desk.id,
        agents.refund_agent.id,
    }


@pytest.mark.django_db
def test_realtime_part_cannot_be_created_under_a_hidden_agent(support_client, agents):
    hidden = support_client.post(
        REALTIME_URL, {"agent_definition": agents.payroll_agent.id}, format="json"
    )
    missing = support_client.post(REALTIME_URL, {"agent_definition": MISSING_ID}, format="json")

    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert not RealtimeAgentDefinition.objects.exists()


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["post", "patch", "delete"])
def test_realtime_part_of_a_view_only_agent_cannot_be_changed(support_client, agents, method):
    agent = agents.order_desk
    if method != "post":
        RealtimeAgentDefinition.objects.create(agent_definition=agent)
    url = REALTIME_URL if method == "post" else f"{REALTIME_URL}{agent.id}/"

    response = getattr(support_client, method)(
        url, {"agent_definition": agent.id, "wake_word": "hello"}, format="json"
    )

    assert response.status_code == 403, response.content
    assert error_context(response.json())["denied_entities"] == denied(agent, "update")
    assert not RealtimeAgentDefinition.objects.filter(wake_word="hello").exists()
    assert RealtimeAgentDefinition.objects.filter(agent_definition=agent).exists() == (
        method != "post"
    )


@pytest.mark.django_db
def test_realtime_part_of_an_agent_with_edit_can_be_changed(support_client, agents):
    agent = agents.refund_agent

    created = support_client.post(REALTIME_URL, {"agent_definition": agent.id}, format="json")
    changed = support_client.patch(f"{REALTIME_URL}{agent.id}/", {"wake_word": "hi"}, format="json")

    assert created.status_code == 201, created.content
    assert changed.status_code == 200, changed.content
    assert RealtimeAgentDefinition.objects.get(agent_definition=agent).wake_word == "hi"


# ---- starting a realtime session ----


@pytest.mark.django_db
def test_realtime_session_needs_view_on_that_agent(support_client, agents, monkeypatch):
    started = []
    # Starting the session itself publishes to the realtime service; only who may start
    # one is under test here.
    monkeypatch.setattr(
        realtime_views.realtime_service,
        "init_realtime_agent_definition",
        lambda **session: started.append(session["agent_definition_id"]) or "connection-key",
    )

    view_only = support_client.post(
        INIT_REALTIME_URL, {"agent_definition_id": agents.order_desk.id}, format="json"
    )
    hidden = support_client.post(
        INIT_REALTIME_URL, {"agent_definition_id": agents.payroll_agent.id}, format="json"
    )
    missing = support_client.post(
        INIT_REALTIME_URL, {"agent_definition_id": MISSING_ID}, format="json"
    )

    assert view_only.status_code == 201, view_only.content
    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert started == [agents.order_desk.id]


# ---- surfaces owned by an agent follow it; shared surfaces do not ----


@pytest.fixture
def surfaces(acme, agents):
    return SimpleNamespace(
        shared=Surface.objects.create(name="Shared", org=acme),
        of_order_desk=Surface.objects.create(
            name="Order desk notes", org=acme, owner_agent=agents.order_desk
        ),
        of_refund_agent=Surface.objects.create(
            name="Refund notes", org=acme, owner_agent=agents.refund_agent
        ),
        of_payroll_agent=Surface.objects.create(
            name="Payroll notes", org=acme, owner_agent=agents.payroll_agent
        ),
    )


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("method", "path"),
    [("get", ""), ("patch", ""), ("delete", ""), ("get", "usage/")],
)
def test_owned_surface_of_a_hidden_agent_is_404(support_client, surfaces, method, path):
    send = getattr(support_client, method)

    hidden = send(f"{SURFACES_URL}{surfaces.of_payroll_agent.id}/{path}", {}, format="json")
    missing = send(f"{SURFACES_URL}{MISSING_ID}/{path}", {}, format="json")

    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert Surface.objects.filter(pk=surfaces.of_payroll_agent.pk, name="Payroll notes").exists()


@pytest.mark.django_db
def test_owned_surface_of_a_hidden_agent_is_left_out_of_list_and_combine(
    support_client, surfaces
):
    listed = support_client.get(SURFACES_URL)
    combine_hidden = support_client.post(
        f"{SURFACES_URL}combine/", {"surface_ids": [surfaces.of_payroll_agent.id]}, format="json"
    )
    combine_missing = support_client.post(
        f"{SURFACES_URL}combine/", {"surface_ids": [MISSING_ID]}, format="json"
    )

    assert listed.status_code == 200, listed.content
    assert {row["name"] for row in rows_of(listed)} == {
        "Shared",
        "Order desk notes",
        "Refund notes",
    }
    assert combine_hidden.status_code == 400, combine_hidden.content
    assert without_digits(combine_hidden) == without_digits(combine_missing)


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["patch", "delete"])
def test_owned_surface_write_needs_edit_on_the_agent(support_client, agents, surfaces, method):
    send = getattr(support_client, method)

    view_only = send(
        f"{SURFACES_URL}{surfaces.of_order_desk.id}/", {"name": "Changed"}, format="json"
    )
    with_edit = send(
        f"{SURFACES_URL}{surfaces.of_refund_agent.id}/", {"name": "Changed"}, format="json"
    )

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert Surface.objects.filter(pk=surfaces.of_order_desk.pk, name="Order desk notes").exists()
    assert with_edit.status_code == {"patch": 200, "delete": 204}[method], with_edit.content
    names_left = list(
        Surface.objects.filter(pk=surfaces.of_refund_agent.pk).values_list("name", flat=True)
    )
    assert names_left == {"patch": ["Changed"], "delete": []}[method]


@pytest.mark.django_db
@pytest.mark.parametrize("method", ["post", "patch"])
def test_surface_given_an_owner_agent_needs_edit_on_it(support_client, agents, surfaces, method):
    def send(owner_agent_id):
        body = {"name": f"Moved to {owner_agent_id}", "owner_agent": owner_agent_id}
        if method == "post":
            return support_client.post(SURFACES_URL, body, format="json")
        return support_client.patch(f"{SURFACES_URL}{surfaces.shared.id}/", body, format="json")

    view_only = send(agents.order_desk.id)
    hidden = send(agents.payroll_agent.id)
    missing = send(MISSING_ID)
    with_edit = send(agents.refund_agent.id)

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert hidden.status_code == 400, hidden.content
    assert without_digits(hidden) == without_digits(missing)
    assert with_edit.status_code in (200, 201), with_edit.content
    assert set(
        Surface.objects.filter(name__startswith="Moved to").values_list("owner_agent", flat=True)
    ) == {agents.refund_agent.id}


@pytest.mark.django_db
def test_shared_surface_is_unchanged(django_user_model, acme, agents, surfaces):
    # No View on any agent: a shared surface is still read and written by the
    # resource-type check on surfaces alone.
    role = make_role(
        acme, "Writer", **{ResourceType.SURFACES.value: int(READ | UPDATE)}
    )
    user = django_user_model.objects.create_user(
        email="writer@example.com", password="StrongPass123!"
    )
    OrganizationUser.objects.create(user=user, org=acme, role=role)
    client = client_of(user, acme)

    listed = client.get(SURFACES_URL)
    changed = client.patch(
        f"{SURFACES_URL}{surfaces.shared.id}/", {"name": "Shared v2"}, format="json"
    )
    deleted = client.delete(f"{SURFACES_URL}{surfaces.shared.id}/")

    assert [row["name"] for row in rows_of(listed)] == ["Shared"]
    assert changed.status_code == 200, changed.content
    assert deleted.status_code == 403, deleted.content
    assert error_codes(deleted.json()) == ["permission_denied"]


# ---- surface usage: names of hidden agents and flows, nothing else ----


@pytest.mark.django_db
def test_surface_usage_shows_names_of_hidden_agents_and_flows(
    support_role, support_client, acme, agents, surfaces
):
    shared = surfaces.shared
    for place in (SurfacePlace.ALL, SurfacePlace.CHAT):
        AgentDefaultSurface.objects.create(
            agent_definition=agents.payroll_agent, surface=shared, place=place
        )
    AgentDefaultSurface.objects.create(
        agent_definition=agents.order_desk, surface=shared, place=SurfacePlace.FLOW
    )
    visible_flow = Graph.objects.create(name="Refunds flow", org=acme)
    hidden_flow = Graph.objects.create(name="Payroll flow", org=acme)
    give_rule(support_role, hidden_flow, 0)
    visible_node = TaskNode.objects.create(
        graph=visible_flow, node_name="Pay out", agent_definition=agents.payroll_agent
    )
    hidden_node = TaskNode.objects.create(
        graph=hidden_flow, node_name="Salaries", agent_definition=agents.order_desk
    )
    for node in (visible_node, hidden_node):
        node.surface_list.add(shared)

    response = support_client.get(f"{SURFACES_URL}{shared.id}/usage/")

    assert response.status_code == 200, response.content
    assert response.json() == {
        "agents": [
            {"id": agents.order_desk.id, "name": "Order desk", "place": "flow"},
            {"id": None, "name": "Payroll agent", "place": None},
        ],
        "flows": [
            {"id": None, "name": "Payroll flow", "nodes": []},
            {
                "id": visible_flow.id,
                "name": "Refunds flow",
                "nodes": [
                    {
                        "id": visible_node.id,
                        "node_name": "Pay out",
                        "node_type": "task",
                        "agent_id": None,
                        "agent_name": "Payroll agent",
                    }
                ],
            },
        ],
        "hidden_agent_count": 0,
        "hidden_flow_count": 0,
    }


# ---- a binned surface follows its agent like a live one ----


@pytest.fixture
def binned_surfaces(surfaces):
    for surface in vars(surfaces).values():
        move_to_recycle_bin(surface, None)
    return surfaces


@pytest.mark.django_db
def test_surface_bin_lists_and_restores_only_by_the_owner_agent(
    support_client, agents, binned_surfaces
):
    listed = support_client.get(f"{SURFACES_URL}recycle-bin/")
    view_only = support_client.post(f"{SURFACES_URL}{binned_surfaces.of_order_desk.id}/restore/")
    bulk = support_client.post(
        f"{SURFACES_URL}recycle-bin/restore/",
        {"ids": [binned_surfaces.of_refund_agent.id, binned_surfaces.of_order_desk.id]},
        format="json",
    )
    with_edit = support_client.post(f"{SURFACES_URL}{binned_surfaces.of_refund_agent.id}/restore/")

    assert listed.status_code == 200, listed.content
    assert {entry["name"] for entry in listed.json()["results"]} == {
        "Shared",
        "Order desk notes",
        "Refund notes",
    }
    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert bulk.status_code == 403, bulk.content
    assert error_context(bulk.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert with_edit.status_code == 200, with_edit.content
    assert set(Surface.objects.values_list("name", flat=True)) == {"Refund notes"}


@pytest.mark.django_db
def test_surface_of_an_agent_in_the_bin_restores_shared_by_edit_on_that_agent(
    support_client, agents, surfaces
):
    """The owner is judged as if it were restored; the surface comes back without it."""
    for surface in (surfaces.of_order_desk, surfaces.of_refund_agent):
        move_to_recycle_bin(surface, None)
    for agent in (agents.order_desk, agents.refund_agent):
        move_to_recycle_bin(agent, None)

    view_only = support_client.post(f"{SURFACES_URL}{surfaces.of_order_desk.id}/restore/")
    with_edit = support_client.post(f"{SURFACES_URL}{surfaces.of_refund_agent.id}/restore/")

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert with_edit.status_code == 200, with_edit.content
    restored = Surface.objects.get(pk=surfaces.of_refund_agent.pk)
    assert restored.owner_agent_id is None


@pytest.mark.django_db
def test_whole_surface_bin_restores_with_an_owner_agent_in_the_bin(
    support_client, agents, surfaces
):
    for surface in (surfaces.shared, surfaces.of_refund_agent):
        move_to_recycle_bin(surface, None)
    move_to_recycle_bin(agents.refund_agent, None)

    response = support_client.post(
        f"{SURFACES_URL}recycle-bin/restore/", {"all": True}, format="json"
    )

    assert response.status_code == 200, response.content
    assert {entry["name"] for entry in response.json()["restored"]} == {"Shared", "Refund notes"}


@pytest.mark.django_db
def test_whole_surface_bin_reports_a_surface_of_a_view_only_owner_and_restores_the_rest(
    support_client, surfaces
):
    for surface in (surfaces.of_order_desk, surfaces.of_refund_agent):
        move_to_recycle_bin(surface, None)

    response = support_client.post(
        f"{SURFACES_URL}recycle-bin/restore/", {"all": True}, format="json"
    )

    assert response.status_code == 200, response.content
    assert [entry["id"] for entry in response.json()["restored"]] == [surfaces.of_refund_agent.id]
    assert [entry["id"] for entry in response.json()["failed"]] == [surfaces.of_order_desk.id]
    assert not Surface.objects.filter(pk=surfaces.of_order_desk.pk).exists()


# ---- chats, recordings and voice channels follow the agent of their realtime part ----


@pytest.fixture
def voice_rows(acme, realtime_parts):
    """A chat with a recording and a voice channel for each agent, and a channel of no agent."""
    rows = {}
    for name, part in vars(realtime_parts).items():
        chat = RealtimeAgentChat.objects.create(rt_agent_definition=part, connection_key=name)
        rows[name] = SimpleNamespace(
            chat=chat,
            recording=ConversationRecording.objects.create(
                rt_agent_chat=chat,
                file=f"recordings/{name}.wav",
                recording_type=ConversationRecording.RecordingType.INBOUND,
            ),
            channel=RealtimeChannel.objects.create(
                org=acme, name=f"Line {name}", realtime_agent_definition=part
            ),
        )
    RealtimeChannel.objects.create(org=acme, name="Line of no agent")
    return SimpleNamespace(**rows)


VOICE_ROUTES = {
    "chat": "/api/realtime-agent-chats/",
    "recording": "/api/conversation-recordings/",
    "channel": "/api/realtime-channels/",
}


@pytest.mark.django_db
@pytest.mark.parametrize("row", list(VOICE_ROUTES))
def test_voice_row_delete_needs_edit_on_the_agent(support_client, agents, voice_rows, row):
    def delete(owner):
        return support_client.delete(f"{VOICE_ROUTES[row]}{getattr(owner, row).id}/")

    view_only = delete(voice_rows.order_desk)
    with_edit = delete(voice_rows.refund_agent)

    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert with_edit.status_code == 204, with_edit.content
    model = type(getattr(voice_rows.order_desk, row))
    assert model.objects.filter(pk=getattr(voice_rows.order_desk, row).pk).exists()
    assert not model.objects.filter(pk=getattr(voice_rows.refund_agent, row).pk).exists()


@pytest.mark.django_db
@pytest.mark.parametrize("row", list(VOICE_ROUTES))
def test_voice_list_omits_the_rows_of_a_hidden_agent(support_client, voice_rows, row):
    response = support_client.get(VOICE_ROUTES[row], {"limit": 100})

    assert response.status_code == 200, response.content
    listed = {item["id"] for item in rows_of(response)}
    assert getattr(voice_rows.order_desk, row).id in listed
    assert getattr(voice_rows.payroll_agent, row).id not in listed


@pytest.mark.django_db
def test_session_items_follow_the_agent_of_their_chat(support_client, acme, voice_rows):
    def item_of(connection_key):
        return RealtimeSessionItem.objects.create(
            org=acme, connection_key=connection_key, data={"audio": "b64"}
        )

    shown = item_of(voice_rows.order_desk.chat.connection_key)
    of_hidden_agent = item_of(voice_rows.payroll_agent.chat.connection_key)
    of_no_chat = item_of("no-chat")

    listed = support_client.get("/api/realtime-session-items/")
    hidden = support_client.get(f"/api/realtime-session-items/{of_hidden_agent.id}/")
    missing = support_client.get(f"/api/realtime-session-items/{MISSING_ID}/")
    without_chat = support_client.get(f"/api/realtime-session-items/{of_no_chat.id}/")

    assert listed.status_code == 200, listed.content
    assert {item["id"] for item in rows_of(listed)} == {shown.id}
    assert hidden.status_code == 404, hidden.content
    assert hidden.json() == missing.json()
    assert without_chat.status_code == 404, without_chat.content


@pytest.mark.django_db
def test_channel_of_no_agent_keeps_the_type_check_and_pointing_one_at_an_agent_needs_edit(
    support_client, agents, realtime_parts, voice_rows
):
    unowned = RealtimeChannel.objects.get(name="Line of no agent")

    def point_at(part):
        return support_client.patch(
            f"{VOICE_ROUTES['channel']}{unowned.id}/",
            {"realtime_agent_definition": part.pk},
            format="json",
        )

    renamed = support_client.patch(
        f"{VOICE_ROUTES['channel']}{unowned.id}/", {"name": "Main line"}, format="json"
    )
    view_only = point_at(realtime_parts.order_desk)
    with_edit = point_at(realtime_parts.refund_agent)

    assert renamed.status_code == 200, renamed.content
    assert view_only.status_code == 403, view_only.content
    assert error_context(view_only.json())["denied_entities"] == denied(agents.order_desk, "update")
    assert with_edit.status_code == 200, with_edit.content
    unowned.refresh_from_db()
    assert unowned.realtime_agent_definition_id == realtime_parts.refund_agent.pk
