"""tables 0327 deletes the CrewAI-era models and what depended on them.

Flows lose their crew nodes and every edge (binned ones included) that starts or ends at
one, while their other nodes and edges stay. The tables of the deleted models go, and so do
the last-edit rows that named them by content type.

Rows are created through the historical models of the state just before 0327, so the
deleted models are still there to seed.
"""

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.utils import timezone

BEFORE = [("tables", "0326_merge_20261218_0833")]
AFTER = [("tables", "0327_delete_crewai_models")]

DELETED_MODEL_NAMES = (
    "Agent",
    "AgentGraphRag",
    "AgentMcpTools",
    "AgentNaiveRag",
    "AgentPythonCodeToolConfigs",
    "AgentPythonCodeTools",
    "AgentSessionMessage",
    "AgentTag",
    "Crew",
    "CrewNode",
    "CrewTag",
    "DefaultAgentConfig",
    "DefaultCrewConfig",
    "GraphRagBasicSearchConfig",
    "GraphRagDriftSearchConfig",
    "GraphRagGlobalSearchConfig",
    "GraphRagLocalSearchConfig",
    "NaiveRagSearchConfig",
    "Task",
    "TaskContext",
    "TaskMcpTools",
    "TaskPythonCodeToolConfigs",
    "TaskPythonCodeTools",
    "TaskSessionMessage",
    "TemplateAgent",
    "UserSessionMessage",
)


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _table_names() -> set[str]:
    with connection.cursor() as cursor:
        return set(connection.introspection.table_names(cursor))


def _tables_of_deleted_models(old_apps) -> set[str]:
    """The tables the deleted models use, taken from the state before the drop, M2M tables included."""
    tables = set()
    for model_name in DELETED_MODEL_NAMES:
        model = old_apps.get_model("tables", model_name)
        tables.add(model._meta.db_table)
        tables.update(
            field.remote_field.through._meta.db_table for field in model._meta.local_many_to_many
        )
    return tables


def _python_node(old_apps, graph, node_name):
    python_code = old_apps.get_model("tables", "PythonCode").objects.create(
        code="def main(): return 1"
    )
    return old_apps.get_model("tables", "PythonNode").objects.create(
        graph=graph, node_name=node_name, python_code=python_code
    )


def _edge(old_apps, graph, start_node, end_node, **extra):
    return old_apps.get_model("tables", "Edge").objects.create(
        graph=graph, start_node_id=start_node.pk, end_node_id=end_node.pk, **extra
    )


def _last_edit(old_apps, model_name, object_id) -> int:
    content_type, _ = old_apps.get_model("contenttypes", "ContentType")._base_manager.get_or_create(
        app_label="tables", model=model_name
    )
    return (
        old_apps.get_model("rbac", "ResourceLastEdit")
        ._base_manager.create(
            content_type=content_type, object_id=object_id, edited_at=timezone.now()
        )
        .pk
    )


def _node_columns(new_apps, model_name, node) -> tuple:
    row = new_apps.get_model("tables", model_name)._base_manager.get(pk=node.pk)
    return row.graph_id, getattr(row, "node_name", None), getattr(row, "node_number", None)


@pytest.mark.django_db(transaction=True)
def test_crew_nodes_and_their_edges_go_and_the_rest_of_the_flow_stays():
    try:
        old_apps = _migrate(BEFORE)
        deleted_tables = _tables_of_deleted_models(old_apps)
        assert deleted_tables <= _table_names()

        organization = old_apps.get_model("rbac", "Organization")._base_manager.create(
            name="crewai-removal"
        )
        crew = old_apps.get_model("tables", "Crew")._base_manager.create(
            org=organization, name="legacy crew"
        )
        graph = old_apps.get_model("tables", "Graph").objects.create(
            org=organization, name="Flow with a crew node", description="", metadata={}
        )
        other_graph = old_apps.get_model("tables", "Graph").objects.create(
            org=organization, name="Flow without one", description="", metadata={}
        )
        crew_node = old_apps.get_model("tables", "CrewNode").objects.create(
            graph=graph, node_name="legacy crew node", crew=crew
        )
        python_node = _python_node(old_apps, graph, "python")
        start_node = old_apps.get_model("tables", "StartNode").objects.create(graph=graph)
        other_python_node = _python_node(old_apps, other_graph, "elsewhere")
        _edge(old_apps, graph, crew_node, python_node)
        _edge(old_apps, graph, python_node, crew_node)
        binned_edge = _edge(
            old_apps,
            graph,
            crew_node,
            start_node,
            active=False,
            soft_deleted_at=timezone.now(),
        )
        kept_edge = _edge(old_apps, graph, python_node, start_node)
        other_graph_edge = _edge(old_apps, other_graph, other_python_node, other_python_node)
        crew_last_edit = _last_edit(old_apps, "crew", crew.pk)
        python_node_last_edit = _last_edit(old_apps, "pythonnode", python_node.pk)
        nodes_before = {
            "PythonNode": [python_node, other_python_node],
            "StartNode": [start_node],
        }

        new_apps = _migrate(AFTER)

        edge_model = new_apps.get_model("tables", "Edge")
        surviving_edges = set(edge_model._base_manager.values_list("pk", flat=True))
        assert surviving_edges == {kept_edge.pk, other_graph_edge.pk}
        assert not edge_model._base_manager.filter(pk=binned_edge.pk).exists()
        for model_name, nodes in nodes_before.items():
            for node in nodes:
                assert _node_columns(new_apps, model_name, node) == (
                    node.graph_id,
                    getattr(node, "node_name", None),
                    getattr(node, "node_number", None),
                )
        assert deleted_tables.isdisjoint(_table_names())
        last_edit_model = new_apps.get_model("rbac", "ResourceLastEdit")
        assert not last_edit_model._base_manager.filter(pk=crew_last_edit).exists()
        assert last_edit_model._base_manager.filter(pk=python_node_last_edit).exists()
        content_type_model = new_apps.get_model("contenttypes", "ContentType")
        assert not content_type_model._base_manager.filter(
            app_label="tables", model__in=[name.lower() for name in DELETED_MODEL_NAMES]
        ).exists()
    finally:
        _migrate_to_leaves()


@pytest.mark.django_db(transaction=True)
def test_decision_table_routes_to_crew_nodes_are_cleared_and_other_routes_stay():
    try:
        old_apps = _migrate(BEFORE)
        organization = old_apps.get_model("rbac", "Organization")._base_manager.create(
            name="crewai-removal-routes"
        )
        crew = old_apps.get_model("tables", "Crew")._base_manager.create(
            org=organization, name="legacy crew"
        )
        graph = old_apps.get_model("tables", "Graph").objects.create(
            org=organization, name="Flow with routes", description="", metadata={}
        )
        crew_node = old_apps.get_model("tables", "CrewNode").objects.create(
            graph=graph, node_name="legacy crew node", crew=crew
        )
        python_node = _python_node(old_apps, graph, "python")

        table = old_apps.get_model("tables", "DecisionTableNode").objects.create(
            graph=graph,
            node_name="table",
            default_next_node_id=crew_node.pk,
            next_error_node_id=python_node.pk,
        )
        group_model = old_apps.get_model("tables", "ConditionGroup")
        group_to_crew = group_model.objects.create(
            decision_table_node=table,
            group_name="to crew",
            group_type="simple",
            next_node_id=crew_node.pk,
        )
        group_to_python = group_model.objects.create(
            decision_table_node=table,
            group_name="to python",
            group_type="simple",
            next_node_id=python_node.pk,
        )
        binned_group_to_crew = group_model._base_manager.create(
            decision_table_node=table,
            group_name="binned to crew",
            group_type="simple",
            next_node_id=crew_node.pk,
            active=False,
            soft_deleted_at=timezone.now(),
        )

        classification_table = old_apps.get_model(
            "tables", "ClassificationDecisionTableNode"
        ).objects.create(
            graph=graph,
            node_name="classification table",
            default_next_node_id=crew_node.pk,
            next_error_node_id=crew_node.pk,
        )
        classification_group_model = old_apps.get_model("tables", "ClassificationConditionGroup")
        classification_group_to_crew = classification_group_model.objects.create(
            classification_decision_table_node=classification_table,
            group_name="to crew",
            next_node_id=crew_node.pk,
        )
        classification_group_to_python = classification_group_model.objects.create(
            classification_decision_table_node=classification_table,
            group_name="to python",
            next_node_id=python_node.pk,
        )

        new_apps = _migrate(AFTER)

        table_row = new_apps.get_model("tables", "DecisionTableNode")._base_manager.get(
            pk=table.pk
        )
        assert table_row.default_next_node_id is None
        assert table_row.next_error_node_id == python_node.pk
        group_rows = new_apps.get_model("tables", "ConditionGroup")._base_manager
        assert group_rows.get(pk=group_to_crew.pk).next_node_id is None
        assert group_rows.get(pk=binned_group_to_crew.pk).next_node_id is None
        assert group_rows.get(pk=group_to_python.pk).next_node_id == python_node.pk

        classification_row = new_apps.get_model(
            "tables", "ClassificationDecisionTableNode"
        )._base_manager.get(pk=classification_table.pk)
        assert classification_row.default_next_node_id is None
        assert classification_row.next_error_node_id is None
        classification_group_rows = new_apps.get_model(
            "tables", "ClassificationConditionGroup"
        )._base_manager
        assert classification_group_rows.get(pk=classification_group_to_crew.pk).next_node_id is None
        assert (
            classification_group_rows.get(pk=classification_group_to_python.pk).next_node_id
            == python_node.pk
        )
    finally:
        _migrate_to_leaves()
