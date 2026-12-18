import pytest
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

import json
from datetime import timedelta

from tables.models import Session
from tables.models.graph_models import Edge, EndNode, Graph, StartNode
from tests.fixtures import *


@pytest.mark.django_db
def test_run_session_stores_a_pending_session_and_hands_the_graph_to_crew(
    auth_client, redis_client_mock, session_data
):
    graph_id = session_data["graph_id"]
    start_node = StartNode.objects.get(graph_id=graph_id)
    end_node = EndNode.objects.create(graph_id=graph_id, output_map={})
    Edge.objects.create(graph_id=graph_id, start_node_id=start_node.id, end_node_id=end_node.id)

    response = auth_client.post(reverse("run-session"), session_data, format="json")

    assert response.status_code == status.HTTP_201_CREATED, response.content
    session = Session.objects.get(pk=response.data["session_id"])
    assert (session.graph_id, session.status) == (graph_id, "pending")
    assert session.variables == session_data["variables"]
    # What crew receives: this session, its variables and the graph's node lists.
    published = [json.loads(call.args[1]) for call in redis_client_mock.publish.call_args_list]
    (session_schema,) = [message for message in published if message.get("id") == session.id]
    assert session_schema["initial_state"] == session_data["variables"]
    # The start node is not sent: the node it leads to becomes the entrypoint.
    assert session_schema["graph"]["graph_id"] == graph_id
    assert session_schema["graph"]["entrypoint"] == session_schema["graph"]["end_node"]["node_name"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    "query_parameters",
    [{}, {"ordering": "-finished_at"}, {"ordering": "id"}],
    ids=["no_query", "ordering_by_finished_at", "ordering_by_id"],
)
@pytest.mark.parametrize("filter_by_graph", [False, True], ids=["all_flows", "one_flow"])
def test_get_session_statuses_counts_sessions_per_flow_and_status(
    auth_client, default_org, query_parameters, filter_by_graph
):
    busy_graph = Graph.objects.create(name="busy", org=default_org)
    quiet_graph = Graph.objects.create(name="quiet", org=default_org)
    # Distinct timestamps: sessions sharing one would fall into one group even when the
    # ordering column is grouped on, hiding the bug.
    started = timezone.now()
    for minutes, session_status in enumerate(("end", "end", "error")):
        moment = started + timedelta(minutes=minutes)
        Session.objects.create(
            graph=busy_graph, status=session_status, created_at=moment, finished_at=moment
        )
    Session.objects.create(graph=quiet_graph, status="end")
    if filter_by_graph:
        query_parameters = {**query_parameters, "graph_id": busy_graph.pk}

    response = auth_client.get(reverse("session-statuses"), query_parameters)

    assert response.status_code == status.HTTP_200_OK, response.content
    expected = {str(busy_graph.pk): {"end": 2, "error": 1}}
    if not filter_by_graph:
        expected[str(quiet_graph.pk)] = {"end": 1}
    assert json.loads(response.content) == expected


@pytest.mark.django_db
def test_get_session_statuses_of_an_unknown_graph_id_is_empty(auth_client, session):
    """A flow that does not exist answers like one the caller cannot view: no statuses."""
    url = reverse("session-statuses")

    response = auth_client.get(url, {"graph_id": 999_999})

    assert response.status_code == status.HTTP_200_OK, response.content
    assert response.data == {}
