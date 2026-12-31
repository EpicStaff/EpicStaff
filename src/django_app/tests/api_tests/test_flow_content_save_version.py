"""Writing a node or an edge through its own endpoint is a change of its flow's version.

Without that, an editor that loaded the flow before the write saves over it without a
conflict, and is never told to reload.

The sweep finds its routes in the router, so a new node route is covered as soon as it is
registered. `PUT .../explanations/`, which takes a `save_version` of its own, is covered in
test_cdt_explanations_api.py.
"""

from dataclasses import dataclass

import pytest
from django.db import transaction
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APIClient

from tables.models import Graph
from tables.models.graph_models import (
    AgentNode,
    AgentNodeTask,
    ClassificationDecisionTableNode,
    DecisionTableNode,
    Edge,
    GraphVersion,
    PythonNode,
    TaskNode,
    TelegramTriggerNode,
)
from tables.services.telegram_trigger_service import TelegramTriggerService, TelegramWebhookStatus
from tables.urls import router
from tests.api_tests.test_flow_content_requires_flows_update import FLOW_CONTENT_BASENAMES
from tests.error_envelope import error_codes
from tests.graph_node_builders import create_node
from tests.helpers import ConcurrentCall
from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403

_ORG_LOOKUP = "__org_id"
_CODE = {"code": "def main(): return 'from the API'", "entrypoint": "main", "libraries": []}


@dataclass(frozen=True)
class Route:
    basename: str
    model: type


def _writable_flow_content_routes() -> list[Route]:
    """Every registered route that writes rows reaching their organization through a flow.

    A saved version belongs to a flow too, but is a copy of its content, not part of it.
    """
    return [
        Route(basename, viewset.queryset.model)
        for _, viewset, basename in router.registry
        if (getattr(viewset, "org_filter_path", None) or "").endswith(f"graph{_ORG_LOOKUP}")
        and hasattr(viewset, "create")
        and hasattr(viewset, "update")
        and viewset.queryset.model is not GraphVersion
    ]


ROUTES = [pytest.param(route, id=route.basename) for route in _writable_flow_content_routes()]


class RecordingChannelLayer:
    def __init__(self):
        self.sent = []

    async def group_send(self, group, message):
        self.sent.append((group, message))


class BrokenChannelLayer:
    def __init__(self):
        self.attempts = 0

    async def group_send(self, group, message):
        self.attempts += 1
        raise ConnectionError("channel layer down")


def _use_channel_layer(mocker, layer):
    mocker.patch("tables.graph_collab.notifications.get_channel_layer", return_value=layer)
    return layer


@pytest.fixture
def channel_layer(mocker) -> RecordingChannelLayer:
    return _use_channel_layer(mocker, RecordingChannelLayer())


@pytest.fixture
def flow(acme):
    return Graph.objects.create(name="versioned-flow", org=acme)


@pytest.fixture
def other_flow(acme):
    return Graph.objects.create(name="other-versioned-flow", org=acme)


def _version(graph) -> int:
    return Graph.objects.values_list("save_version", flat=True).get(pk=graph.pk)


def _save_flow(client, graph, save_version, **node_lists):
    return client.post(
        reverse("graphs-save-flow", args=[graph.pk]),
        {"save_version": save_version, **node_lists},
        format="json",
    )


def _detail_url(row) -> str:
    return reverse(f"{row._meta.model_name}-detail", args=[row.pk])


def _create_row(model, graph):
    if model is Edge:
        ends = [create_node(PythonNode, graph) for _ in range(2)]
        return Edge.objects.create(
            graph=graph, start_node_id=ends[0].pk, end_node_id=ends[1].pk, metadata={}
        )
    if model is AgentNodeTask:
        return AgentNodeTask.objects.create(
            agent_node=create_node(AgentNode, graph), name="step", order=0
        )
    return create_node(model, graph)


def _create_body(model, graph) -> dict:
    if model is Edge:
        ends = [create_node(PythonNode, graph) for _ in range(2)]
        return {
            "graph": graph.pk,
            "start_node_id": ends[0].pk,
            "end_node_id": ends[1].pk,
            "metadata": {},
        }
    if model is AgentNodeTask:
        return {"agent_node": create_node(AgentNode, graph).pk, "name": "step", "order": 0}
    # What some node types need and the others ignore, so a new type usually fits as it is.
    return {
        "graph": graph.pk,
        "node_name": "created",
        "metadata": {},
        "python_code": _CODE,
        "variables": {},
        "output_map": {},
        "content": "note",
        "fields": [],
        "condition_groups": [],
    }


def _change_body(model) -> dict:
    if model is AgentNodeTask:
        return {"instructions": "from the API"}
    # Only the canvas look: a flow save overwrites it like any other field.
    return {"metadata": {"color": "#123456"}}


def _write(client, change, route, graph, row):
    if change == "create":
        return client.post(
            reverse(f"{route.basename}-list"), _create_body(route.model, graph), format="json"
        )
    if change == "update":
        return client.patch(_detail_url(row), _change_body(route.model), format="json")
    return client.delete(_detail_url(row))


@pytest.mark.parametrize("change", ["create", "update", "delete"])
@pytest.mark.parametrize("route", ROUTES)
@pytest.mark.django_db
def test_a_write_makes_the_loaded_flow_stale_and_tells_its_editors(
    acme_admin_client,
    admin_acme,
    channel_layer,
    django_capture_on_commit_callbacks,
    flow,
    route,
    change,
):
    row = None if change == "create" else _create_row(route.model, flow)
    loaded_version = _version(flow)

    with django_capture_on_commit_callbacks(execute=True):
        response = _write(acme_admin_client, change, route, flow, row)

    assert response.status_code < 300, response.content
    current_version = _version(flow)
    messages = list(channel_layer.sent)
    stale_save = _save_flow(acme_admin_client, flow, loaded_version)
    assert stale_save.status_code == status.HTTP_409_CONFLICT, "the write left the version as is"
    assert error_codes(stale_save.json()) == ["graph_version_conflict"]
    [(group, message)] = messages
    assert group == f"graph_edit_{flow.pk}"
    assert message["type"] == "graph_saved"
    assert message["graph_id"] == flow.pk
    assert message["new_save_version"] == current_version
    assert message["saved_by"]["user_id"] == admin_acme.pk
    fresh_save = _save_flow(acme_admin_client, flow, current_version)
    assert fresh_save.status_code == status.HTTP_200_OK, fresh_save.content


def test_the_sweep_reaches_every_known_flow_content_route():
    assert {route.basename for route in _writable_flow_content_routes()} == set(
        FLOW_CONTENT_BASENAMES
    )


@pytest.mark.django_db
def test_a_stale_flow_save_cannot_overwrite_a_node_changed_through_its_endpoint(
    acme_admin_client, flow
):
    node = create_node(PythonNode, flow)
    loaded_version = _version(flow)
    editors_copy = {
        "id": node.pk,
        "graph": flow.pk,
        "node_name": "from the editor",
        "python_code": {**_CODE, "code": "def main(): return 'from the editor'"},
    }

    patched = acme_admin_client.patch(
        _detail_url(node), {"node_name": "from the API", "python_code": _CODE}, format="json"
    )
    assert patched.status_code == status.HTTP_200_OK, patched.content
    stale_save = _save_flow(
        acme_admin_client, flow, loaded_version, python_node_list=[editors_copy]
    )

    assert stale_save.status_code == status.HTTP_409_CONFLICT, stale_save.content
    node = PythonNode.objects.select_related("python_code").get(pk=node.pk)
    assert node.node_name == "from the API"
    assert node.python_code.code == _CODE["code"]


@pytest.mark.django_db(transaction=True)
def test_a_patch_that_waited_for_a_flow_save_keeps_what_the_save_wrote(acme_admin_client, flow):
    node = create_node(PythonNode, flow, node_name="as loaded by the patch")
    patch_color = ConcurrentCall(
        lambda: acme_admin_client.patch(
            _detail_url(node), {"metadata": {"color": "#123456"}}, format="json"
        )
    )
    saved_by_the_editor = {
        "id": node.pk,
        "graph": flow.pk,
        "node_name": "from the editor",
        "python_code": _CODE,
    }

    # The flow save is not committed until this block ends, and the PATCH waits for it.
    with transaction.atomic():
        flow_save = _save_flow(
            acme_admin_client, flow, _version(flow), python_node_list=[saved_by_the_editor]
        )
        patch_color.start_and_wait_until_blocked()
    patched = patch_color.result()

    assert flow_save.status_code == status.HTTP_200_OK, flow_save.content
    assert patched.status_code == status.HTTP_200_OK, patched.content
    node.refresh_from_db()
    assert (node.node_name, node.metadata) == ("from the editor", {"color": "#123456"})


@pytest.mark.parametrize(
    "model", [PythonNode, DecisionTableNode, ClassificationDecisionTableNode, AgentNodeTask]
)
@pytest.mark.django_db
def test_moving_a_row_to_another_flow_versions_both_flows(
    acme_admin_client, channel_layer, django_capture_on_commit_callbacks, flow, other_flow, model
):
    row = _create_row(model, flow)
    if model is AgentNodeTask:
        new_parent = {"agent_node": create_node(AgentNode, other_flow).pk}
    else:
        new_parent = {"graph": other_flow.pk}
    versions_before = {graph.pk: _version(graph) for graph in (flow, other_flow)}

    with django_capture_on_commit_callbacks(execute=True):
        response = acme_admin_client.patch(_detail_url(row), new_parent, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    versions_after = {graph.pk: _version(graph) for graph in (flow, other_flow)}
    assert versions_after[flow.pk] > versions_before[flow.pk]
    assert versions_after[other_flow.pk] > versions_before[other_flow.pk]
    assert sorted(
        (message["graph_id"], message["new_save_version"]) for _, message in channel_layer.sent
    ) == sorted(versions_after.items())


@pytest.mark.django_db
def test_editors_are_told_only_once_the_write_is_committed(
    acme_admin_client, channel_layer, django_capture_on_commit_callbacks, flow
):
    node = create_node(PythonNode, flow)

    with django_capture_on_commit_callbacks() as callbacks:
        response = acme_admin_client.patch(
            _detail_url(node), {"node_name": "renamed"}, format="json"
        )
    assert response.status_code == status.HTTP_200_OK, response.content
    sent_before_commit = list(channel_layer.sent)
    for callback in callbacks:
        callback()

    assert sent_before_commit == []
    assert len(channel_layer.sent) == 1


@pytest.mark.django_db
def test_a_write_succeeds_when_the_broadcast_fails(
    acme_admin_client, mocker, django_capture_on_commit_callbacks, flow
):
    layer = _use_channel_layer(mocker, BrokenChannelLayer())
    node = create_node(PythonNode, flow)
    version_before = _version(flow)

    with django_capture_on_commit_callbacks(execute=True):
        response = acme_admin_client.patch(
            _detail_url(node), {"node_name": "saved anyway"}, format="json"
        )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert layer.attempts == 1
    assert PythonNode.objects.get(pk=node.pk).node_name == "saved anyway"
    assert _version(flow) > version_before


@pytest.mark.django_db
def test_a_system_api_key_write_versions_the_flow(
    env_api_key, acme, channel_layer, django_capture_on_commit_callbacks, flow
):
    # A system key acts as no user, so there is no editor id or name to put in the broadcast.
    raw_key, _ = env_api_key
    client = APIClient()
    client.credentials(HTTP_X_API_KEY=raw_key, HTTP_X_ORGANIZATION_ID=str(acme.pk))
    node = create_node(PythonNode, flow)
    version_before = _version(flow)

    with django_capture_on_commit_callbacks(execute=True):
        response = client.patch(_detail_url(node), {"node_name": "by a script"}, format="json")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _version(flow) > version_before


# ---- what must not raise the version ----


def _invalid_create(client, flow, beta_flow):
    return client.post(reverse("pythonnode-list"), {"graph": flow.pk}, format="json")


def _create_in_a_foreign_flow(client, flow, beta_flow):
    body = _create_body(PythonNode, beta_flow)
    return client.post(reverse("pythonnode-list"), body, format="json")


def _condition_group_refused_after_the_node_is_written(client, flow, beta_flow):
    group = {
        "group_name": "g",
        "group_type": "simple",
        "order": 0,
        "next_node_id": create_node(PythonNode, beta_flow).pk,
    }
    return client.patch(
        _detail_url(create_node(DecisionTableNode, flow)),
        {"node_name": "renamed", "condition_groups": [group]},
        format="json",
    )


def _task_refused_after_it_is_written(client, flow, beta_flow):
    other_agents_task = _create_row(AgentNodeTask, flow)
    return client.patch(
        _detail_url(_create_row(AgentNodeTask, flow)),
        {"order": 1, "context_tasks": [other_agents_task.pk]},
        format="json",
    )


def _stale_hash(model):
    def _patch(client, flow, beta_flow):
        return client.patch(
            _detail_url(create_node(model, flow)),
            {"node_name": "renamed", "content_hash": "stale"},
            format="json",
        )

    return _patch


def _patch_foreign_node(client, flow, beta_flow):
    node = create_node(PythonNode, beta_flow)
    return client.patch(_detail_url(node), {"node_name": "renamed"}, format="json")


def _delete_foreign_node(client, flow, beta_flow):
    return client.delete(_detail_url(create_node(PythonNode, beta_flow)))


@pytest.mark.parametrize(
    ("write", "expected_status"),
    [
        pytest.param(_invalid_create, 400, id="invalid-create"),
        pytest.param(_create_in_a_foreign_flow, 400, id="create-in-a-foreign-flow"),
        pytest.param(
            _condition_group_refused_after_the_node_is_written, 400, id="decision-table-group"
        ),
        pytest.param(_task_refused_after_it_is_written, 400, id="agent-task"),
        pytest.param(_stale_hash(PythonNode), 409, id="stale-hash"),
        pytest.param(_stale_hash(DecisionTableNode), 409, id="stale-hash-decision-table"),
        pytest.param(_patch_foreign_node, 404, id="patch-foreign-node"),
        pytest.param(_delete_foreign_node, 404, id="delete-foreign-node"),
    ],
)
@pytest.mark.django_db
def test_a_refused_write_leaves_the_version_and_tells_nobody(
    acme_admin_client,
    channel_layer,
    django_capture_on_commit_callbacks,
    beta,
    flow,
    write,
    expected_status,
):
    beta_flow = Graph.objects.create(name="beta-versioned-flow", org=beta)
    versions_before = (_version(flow), _version(beta_flow))

    with django_capture_on_commit_callbacks(execute=True):
        response = write(acme_admin_client, flow, beta_flow)

    assert response.status_code == expected_status, response.content
    assert (_version(flow), _version(beta_flow)) == versions_before
    assert channel_layer.sent == []


@pytest.mark.parametrize(
    ("model", "action"),
    [
        pytest.param(PythonNode, "", id="retrieve"),
        pytest.param(TaskNode, "combine/", id="task-combine"),
        pytest.param(AgentNode, "combine/", id="agent-combine"),
        pytest.param(TelegramTriggerNode, "webhook-info/", id="telegram-webhook-info"),
    ],
)
@pytest.mark.django_db
def test_a_read_leaves_the_version_and_tells_nobody(
    acme_admin_client, channel_layer, mocker, django_capture_on_commit_callbacks, flow, model, action
):
    # Telegram itself is asked for this status.
    mocker.patch.object(
        TelegramTriggerService,
        "get_webhook_status",
        return_value=TelegramWebhookStatus(None, None, None, None, None, None, None),
    )
    node = create_node(model, flow)
    version_before = _version(flow)

    with django_capture_on_commit_callbacks(execute=True):
        response = acme_admin_client.get(f"{_detail_url(node)}{action}")

    assert response.status_code == status.HTTP_200_OK, response.content
    assert _version(flow) == version_before
    assert channel_layer.sent == []
