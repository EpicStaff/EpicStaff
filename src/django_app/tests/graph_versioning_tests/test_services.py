"""GraphVersioningService: restore and create-from-version outcomes."""

import pytest

from tables.models import AgentNode, GraphVersion, Label
from tests.fixtures import *  # noqa: F401,F403


@pytest.mark.django_db
def test_restore_version_brings_back_a_deleted_agent_node(service, graph, agent_definition):
    AgentNode.objects.create(graph=graph, node_name="an", agent_definition=agent_definition)
    version = service.save_version(graph, name="snap-with-agent")
    graph.agent_node_list.all().delete()

    service.restore_version(version, backup=False, expected_save_version=graph.save_version)

    assert list(graph.agent_node_list.values_list("node_name", "agent_definition_id")) == [
        ("an", agent_definition.id)
    ]


@pytest.mark.parametrize("operation", ["restore", "create_graph"])
@pytest.mark.django_db
def test_missing_agent_definition_is_nulled_with_a_warning(
    service, graph, agent_definition, default_org, operation
):
    AgentNode.objects.create(graph=graph, node_name="an", agent_definition=agent_definition)
    version = service.save_version(graph, name="snap-agent-present")
    agent_definition.delete()

    if operation == "restore":
        result = service.restore_version(
            version, backup=False, expected_save_version=graph.save_version
        )
        target = graph
    else:
        result = service.create_graph_from_version(version)
        target = Graph.objects.get(id=result["graph_id"])

    assert [warning["type"] for warning in result["warnings"]] == ["fk_nulled"]
    assert list(target.agent_node_list.values_list("agent_definition_id", flat=True)) == [None]


@pytest.mark.django_db
def test_restore_backup_of_a_max_length_version_name_still_fits(service, graph):
    max_length = GraphVersion._meta.get_field("name").max_length
    version = service.save_version(graph, name="v" * max_length)

    result = service.restore_version(
        version, backup=True, expected_save_version=graph.save_version
    )

    backup = GraphVersion.objects.get(id=result["auto_backup_version_id"])
    assert len(backup.name) == max_length


@pytest.mark.django_db
def test_create_graph_from_version_copies_nodes_into_a_new_flow(
    service, graph, agent_definition, default_org
):
    AgentNode.objects.create(graph=graph, node_name="an", agent_definition=agent_definition)
    version = service.save_version(graph, name="my-snapshot-name")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    assert result["created"] is True
    assert new_graph.id != graph.id
    assert new_graph.name == f"{graph.name} from my-snapshot-name"
    assert list(new_graph.agent_node_list.values_list("agent_definition_id", flat=True)) == [
        agent_definition.id
    ]
    assert new_graph.versions.count() == 0
    assert graph.agent_node_list.count() == 1


@pytest.mark.django_db
def test_create_graph_from_version_twice_gives_distinct_names(service, graph, default_org):
    version = service.save_version(graph, name=graph.name)

    first = Graph.objects.get(id=service.create_graph_from_version(version)["graph_id"])
    second = Graph.objects.get(id=service.create_graph_from_version(version)["graph_id"])

    assert first.name != second.name


@pytest.mark.django_db
def test_create_graph_from_version_copies_flow_labels_but_not_tool_labels(
    service, graph, default_org
):
    flow_label = Label.objects.create(name="flow-only", scope=Label.Scope.FLOW, org=default_org)
    tool_label = Label.objects.create(name="tool-only", scope=Label.Scope.TOOL, org=default_org)
    graph.labels.set([flow_label, tool_label])
    version = service.save_version(graph, name="mixed-scope-snap")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    assert set(new_graph.labels.values_list("id", flat=True)) == {flow_label.id}
