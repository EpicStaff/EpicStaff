import pytest
from django.urls import reverse
from rest_framework import status

from tables.models.graph_models import (
    ConditionGroup,
    DecisionTableNode,
    Edge,
    PythonNode,
)
from tests.fixtures import *  # noqa: F401,F403


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _save_url(graph_id: int) -> str:
    return reverse("graphs-save-flow", args=[graph_id])


_PYTHON_CODE_DATA = {
    "code": "def main(): return 42",
    "entrypoint": "main",
    "libraries": [],
}


def _make_python_node_payload(graph_id, temp_id, name="PN"):
    return {
        "graph": graph_id,
        "temp_id": temp_id,
        "node_name": name,
        "python_code": _PYTHON_CODE_DATA,
    }


def _make_group(group_name, order, group_type="simple", **kwargs):
    """Build a condition group dict. Accepts expression, manipulation, next_node_id, next_node_temp_id."""
    group = {
        "group_name": group_name,
        "group_type": group_type,
        "order": order,
    }
    group.update(kwargs)
    return group


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def python_node_a(graph, python_code) -> PythonNode:
    return PythonNode.objects.create(
        graph=graph, python_code=python_code, node_name="pn_a"
    )


@pytest.fixture
def decision_table_node(graph) -> DecisionTableNode:
    return DecisionTableNode.objects.create(graph=graph, node_name="dt_node")


# ---------------------------------------------------------------------------
# CREATE — mixed routing: some groups real, some temp, node-level temp
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_dtn_mixed_real_and_temp_routing(auth_client, graph, python_node_a):
    temp_new = "cccc0001-0001-0001-0001-cccccccccccc"

    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            _make_python_node_payload(graph.id, temp_new, "pn_new"),
        ],
        "decision_table_node_list": [
            {
                "graph": graph.id,
                "node_name": "dt_mixed",
                "default_next_node_temp_id": temp_new,
                "next_error_node_id": python_node_a.id,
                "condition_groups": [
                    _make_group("real_route", 0, next_node_id=python_node_a.id),
                    _make_group(
                        "temp_route",
                        1,
                        expression="val + 1",
                        next_node_temp_id=temp_new,
                    ),
                ],
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    pn_new = PythonNode.objects.get(graph=graph, node_name="pn_new")
    dt = DecisionTableNode.objects.get(graph=graph, node_name="dt_mixed")

    assert dt.default_next_node_id == pn_new.id
    assert dt.next_error_node_id == python_node_a.id

    groups = ConditionGroup.objects.filter(decision_table_node=dt).order_by("order")
    assert groups[0].next_node_id == python_node_a.id
    assert groups[1].next_node_id == pn_new.id
    assert groups[1].expression == "val + 1"


# ---------------------------------------------------------------------------
# UPDATE — clear all condition groups
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_dtn_clear_all_groups(auth_client, graph, decision_table_node):
    ConditionGroup.objects.create(
        decision_table_node=decision_table_node,
        group_name="old",
        group_type="simple",
        order=0,
    )
    assert (
        ConditionGroup.objects.filter(decision_table_node=decision_table_node).count()
        == 1
    )

    payload = {
        "save_version": graph.save_version,
        "decision_table_node_list": [
            {
                "id": decision_table_node.id,
                "graph": graph.id,
                "node_name": "dt_node",
                "condition_groups": [],
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content
    assert (
        ConditionGroup.objects.filter(decision_table_node=decision_table_node).count()
        == 0
    )


# ---------------------------------------------------------------------------
# UPDATE — replace groups with new routing to new temp_id nodes
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_update_dtn_replace_groups_with_temp_routing(
    auth_client, graph, decision_table_node
):
    old_group = ConditionGroup.objects.create(
        decision_table_node=decision_table_node,
        group_name="old_group",
        group_type="simple",
        order=0,
    )

    temp_pn = "dddd0001-0001-0001-0001-dddddddddddd"
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            _make_python_node_payload(graph.id, temp_pn, "pn_replacement"),
        ],
        "decision_table_node_list": [
            {
                "id": decision_table_node.id,
                "graph": graph.id,
                "node_name": "dt_node",
                "default_next_node_temp_id": temp_pn,
                "condition_groups": [
                    _make_group(
                        "new_group",
                        0,
                        group_type="complex",
                        expression="x + y",
                        manipulation="uppercase",
                        next_node_temp_id=temp_pn,
                    ),
                ],
            }
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content

    # Old group gone
    assert not ConditionGroup.objects.filter(id=old_group.id).exists()

    pn = PythonNode.objects.get(graph=graph, node_name="pn_replacement")
    decision_table_node.refresh_from_db()
    assert decision_table_node.default_next_node_id == pn.id

    new_group = ConditionGroup.objects.get(decision_table_node=decision_table_node)
    assert new_group.group_name == "new_group"
    assert new_group.group_type == "complex"
    assert new_group.expression == "x + y"
    assert new_group.manipulation == "uppercase"
    assert new_group.next_node_id == pn.id


# ---------------------------------------------------------------------------
# DTN + edge chain: DTN default routes to new PN, edge connects them
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_dtn_with_edge_chain_to_new_python_nodes(auth_client, graph):
    temp_dt = "eeee0001-0001-0001-0001-eeeeeeeeeeee"
    temp_pn1 = "eeee0002-0002-0002-0002-eeeeeeeeeeee"
    temp_pn2 = "eeee0003-0003-0003-0003-eeeeeeeeeeee"

    payload = {
        "save_version": graph.save_version,
        "python_node_list": [
            _make_python_node_payload(graph.id, temp_pn1, "chain_1"),
            _make_python_node_payload(graph.id, temp_pn2, "chain_2"),
        ],
        "decision_table_node_list": [
            {
                "graph": graph.id,
                "node_name": "dt_chain",
                "temp_id": temp_dt,
                "default_next_node_temp_id": temp_pn1,
                "condition_groups": [
                    _make_group("route_to_2", 0, next_node_temp_id=temp_pn2),
                ],
            }
        ],
        "edge_list": [
            {
                "graph": graph.id,
                "start_temp_id": temp_dt,
                "end_temp_id": temp_pn1,
                "metadata": {},
            },
            {
                "graph": graph.id,
                "start_temp_id": temp_pn1,
                "end_temp_id": temp_pn2,
                "metadata": {},
            },
        ],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_200_OK, resp.content

    dt = DecisionTableNode.objects.get(graph=graph, node_name="dt_chain")
    pn1 = PythonNode.objects.get(graph=graph, node_name="chain_1")
    pn2 = PythonNode.objects.get(graph=graph, node_name="chain_2")

    assert dt.default_next_node_id == pn1.id
    group = ConditionGroup.objects.get(decision_table_node=dt)
    assert group.next_node_id == pn2.id

    assert Edge.objects.filter(
        graph=graph, start_node_id=dt.id, end_node_id=pn1.id
    ).exists()
    assert Edge.objects.filter(
        graph=graph, start_node_id=pn1.id, end_node_id=pn2.id
    ).exists()


# ---------------------------------------------------------------------------
# Validation — ambiguous or unresolvable routing refuses the whole save
# ---------------------------------------------------------------------------

_TEMP = "ffff0001-0001-0001-0001-ffffffffffff"
_UNKNOWN_TEMP = "00000000-0000-0000-0000-000000000000"


@pytest.mark.django_db
@pytest.mark.parametrize(
    "routing",
    [
        {"default_next_node_id": "real", "default_next_node_temp_id": _TEMP},
        {"condition_groups": [{"next_node_id": "real", "next_node_temp_id": _TEMP}]},
        {"default_next_node_temp_id": _UNKNOWN_TEMP},
        {"condition_groups": [{"next_node_temp_id": _UNKNOWN_TEMP}]},
        {"default_next_node_id": 999999},
    ],
    ids=[
        "default-id-and-temp-id",
        "group-id-and-temp-id",
        "default-unknown-temp-id",
        "group-unknown-temp-id",
        "default-nonexistent-id",
    ],
)
def test_dtn_ambiguous_or_unknown_routing_rejected(
    auth_client, graph, python_node_a, routing
):
    def _resolve(value):
        return python_node_a.id if value == "real" else value

    node = {"graph": graph.id, "node_name": "dt_bad_routing"}
    for field, value in routing.items():
        if field == "condition_groups":
            node[field] = [
                _make_group("bad_group", 0, **{k: _resolve(v) for k, v in group.items()})
                for group in value
            ]
        else:
            node[field] = _resolve(value)
    payload = {
        "save_version": graph.save_version,
        "python_node_list": [_make_python_node_payload(graph.id, _TEMP, "pn_unused")],
        "decision_table_node_list": [node],
    }
    resp = auth_client.post(_save_url(graph.id), payload, format="json")

    assert resp.status_code == status.HTTP_400_BAD_REQUEST, resp.content
    assert any(str(item["attr"]).startswith("decision_table_node_list.") for item in resp.data["errors"])
    assert not DecisionTableNode.objects.filter(node_name="dt_bad_routing").exists()
    assert not PythonNode.objects.filter(node_name="pn_unused").exists()
