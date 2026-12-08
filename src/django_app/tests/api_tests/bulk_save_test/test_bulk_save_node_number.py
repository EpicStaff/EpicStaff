import pytest
from django.urls import reverse
from rest_framework import status

from tables.models import Graph
from tables.models.graph_models import PythonNode
from tables.models.python_models import PythonCode
from tests.fixtures import *  # noqa: F401,F403

_PYTHON_CODE_DATA = {"code": "def main(): return 42", "entrypoint": "main", "libraries": []}

# One create payload (besides `graph`, `node_name` and the hint) per numbered node list, in
# NODE_TYPE_REGISTRY order — the order bulk save writes them in.
NUMBERED_CREATE_PAYLOADS = {
    "python_node_list": {"python_code": _PYTHON_CODE_DATA},
    "file_extractor_node_list": {},
    "key_value_node_list": {},
    "audio_transcription_node_list": {},
    "subgraph_node_list": {},
    "classification_decision_table_node_list": {},
    "decision_table_node_list": {},
    "knowledge_node_list": {},
    "webhook_trigger_node_list": {"python_code": _PYTHON_CODE_DATA, "metadata": {}},
    "telegram_trigger_node_list": {"fields": []},
    "schedule_trigger_node_list": {},
    "task_node_list": {},
    "agent_node_list": {},
}


def _save(client, graph: Graph, **node_lists):
    graph.refresh_from_db()
    return client.post(
        reverse("graphs-save-flow", args=[graph.id]),
        {"save_version": graph.save_version, **node_lists},
        format="json",
    )


def _new(list_key: str, graph: Graph, node_name: str, hint: int | None = None) -> dict:
    item = {"graph": graph.id, "node_name": node_name, **NUMBERED_CREATE_PAYLOADS[list_key]}
    if hint is not None:
        item["node_number_hint"] = hint
    return item


def _python(graph: Graph, node_name: str, hint: int | None = None) -> dict:
    return _new("python_node_list", graph, node_name, hint)


def _numbers_by_name(response) -> dict[str, int]:
    assert response.status_code == status.HTTP_200_OK, response.content
    return {
        node["node_name"]: node["node_number"]
        for list_key in NUMBERED_CREATE_PAYLOADS
        for node in response.data[list_key]
    }


def _graph_seq(graph: Graph) -> int:
    graph.refresh_from_db()
    return graph.node_number_seq


def _python_node(graph: Graph, node_name: str) -> PythonNode:
    python_code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    return PythonNode.objects.create(graph=graph, python_code=python_code, node_name=node_name)


@pytest.fixture
def graph_with_python_nodes_1_and_2_then_2_deleted(graph) -> Graph:
    _python_node(graph, "kept")
    _python_node(graph, "deleted").delete()
    return graph


def _set_counter(graph: Graph, value: int) -> None:
    Graph.objects.filter(pk=graph.pk).update(node_number_seq=value)


# (counter before the save, python items, agent items, expected numbers by name, counter after).
# An item is (node_name, hint); a hint of None sends none. Bulk save writes python before agent.
HINT_ORDERING_CASES = [
    pytest.param(
        0,
        [("first", 1), ("third", 3)],
        [("second", 2)],
        {"first": 1, "second": 2, "third": 3},
        3,
        id="hints-keep-canvas-order-across-types",
    ),
    pytest.param(
        # The editor showed #6..#9 above a counter of 5; unsaved #6 was deleted before saving.
        5,
        [("hint7", 7), ("hint9", 9)],
        [("hint8", 8)],
        {"hint7": 6, "hint8": 7, "hint9": 8},
        8,
        id="deleted-unsaved-node-leaves-no-gap",
    ),
    pytest.param(
        0,
        [("a", 5), ("b", 5)],
        [("c", 2)],
        {"c": 1, "a": 2, "b": 3},
        3,
        id="duplicate-hints-keep-original-order",
    ),
    pytest.param(
        0,
        [("unhinted python", None), ("hint9", 9)],
        [("unhinted agent", None), ("hint3", 3)],
        {"hint3": 1, "hint9": 2, "unhinted python": 3, "unhinted agent": 4},
        4,
        id="unhinted-follow-hinted",
    ),
]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("counter", "python_items", "agent_items", "expected_numbers", "expected_counter"),
    HINT_ORDERING_CASES,
)
def test_new_nodes_take_the_next_numbers_in_hint_order(
    auth_client, graph, counter, python_items, agent_items, expected_numbers, expected_counter
):
    _set_counter(graph, counter)

    response = _save(
        auth_client,
        graph,
        python_node_list=[_python(graph, name, hint) for name, hint in python_items],
        agent_node_list=[_new("agent_node_list", graph, name, hint) for name, hint in agent_items],
    )

    assert _numbers_by_name(response) == expected_numbers
    assert _graph_seq(graph) == expected_counter


@pytest.mark.django_db
def test_hint_of_a_deleted_node_is_not_reused(
    auth_client, graph_with_python_nodes_1_and_2_then_2_deleted
):
    graph = graph_with_python_nodes_1_and_2_then_2_deleted

    response = _save(auth_client, graph, python_node_list=[_python(graph, "new", hint=2)])

    assert _numbers_by_name(response)["new"] == 3
    assert _graph_seq(graph) == 3


@pytest.mark.django_db
def test_update_ignores_hint_and_does_not_consume_a_number(auth_client, graph):
    existing = _python_node(graph, "existing")

    response = _save(
        auth_client,
        graph,
        python_node_list=[
            {**_python(graph, "existing", hint=50), "id": existing.id},
            _python(graph, "new", hint=7),
        ],
    )

    assert _numbers_by_name(response) == {"existing": 1, "new": 2}
    assert _graph_seq(graph) == 2


@pytest.mark.django_db
def test_unnumbered_nodes_do_not_consume_block_numbers(auth_client, graph):
    response = _save(
        auth_client,
        graph,
        start_node_list=[{"graph": graph.id, "variables": {}}],
        end_node_list=[{"graph": graph.id, "output_map": {}}],
        graph_note_list=[{"graph": graph.id, "content": "note", "metadata": {}}],
        python_node_list=[_python(graph, "only", hint=1)],
    )

    assert _numbers_by_name(response) == {"only": 1}
    assert _graph_seq(graph) == 1


@pytest.mark.django_db
def test_hint_below_one_is_rejected(auth_client, graph):
    response = _save(auth_client, graph, python_node_list=[_python(graph, "only", hint=0)])

    assert response.status_code == status.HTTP_400_BAD_REQUEST, response.content
    assert not PythonNode.objects.filter(graph=graph).exists()
    assert _graph_seq(graph) == 0


@pytest.mark.django_db
def test_two_classification_decision_tables_with_the_same_name_save(auth_client, graph):
    list_key = "classification_decision_table_node_list"

    response = _save(
        auth_client,
        graph,
        **{list_key: [_new(list_key, graph, "Router"), _new(list_key, graph, "Router")]},
    )

    assert response.status_code == status.HTTP_200_OK, response.content
    assert sorted(node["node_number"] for node in response.data[list_key]) == [1, 2]


@pytest.mark.django_db
def test_every_numbered_node_type_receives_its_assigned_number(auth_client, graph):
    # Hints descend against registry order, so a type only gets the number its hint ranks it
    # at when its saveable passes the assigned number through to the model. The hints sit far
    # above the block, so they can only be ordering keys.
    list_keys = list(NUMBERED_CREATE_PAYLOADS)
    node_count = len(list_keys)
    node_lists = {
        key: [_new(key, graph, key, hint=100 - position)]
        for position, key in enumerate(list_keys)
    }

    response = _save(auth_client, graph, **node_lists)

    assert _numbers_by_name(response) == {
        key: node_count - position for position, key in enumerate(list_keys)
    }
    assert _graph_seq(graph) == node_count
