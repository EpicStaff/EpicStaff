"""Layer 3 tests: GraphVersioningService."""

import pytest

from tables.import_export.constants import IMPORT_VERSION
from tables.import_export.enums import EntityType
from tables.models import GraphVersion
from tests.fixtures import *  # noqa: F401,F403


# ---------------------------------------------------------------------------
# Group A: save_version — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_save_version_creates_graph_version_row(service, graph):
    version = service.save_version(graph, name="v1", description="first save")

    assert GraphVersion.objects.filter(id=version.id).exists()
    assert version.graph_id == graph.id
    assert version.name == "v1"
    assert version.description == "first save"


@pytest.mark.django_db
def test_save_version_snapshot_contains_version_field(service, graph):
    version = service.save_version(graph, name="v1")

    assert version.snapshot["version"] == IMPORT_VERSION


@pytest.mark.django_db
def test_save_version_records_dependencies_for_agent_node(
    service, graph, agent_definition
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )

    version = service.save_version(graph, name="with-agent")

    assert EntityType.AGENT_DEFINITION.value in version.dependencies
    assert (
        agent_definition.id in version.dependencies[EntityType.AGENT_DEFINITION.value]
    )


@pytest.mark.django_db
def test_save_version_default_description_is_empty(service, graph):
    version = service.save_version(graph, name="no-desc")

    assert version.description == ""


# ---------------------------------------------------------------------------
# Group B: restore_version happy path — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_restore_version_returns_response_dict_structure(service, graph):
    version = service.save_version(graph, name="snap")

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    assert result["restored"] is True
    assert result["graph_id"] == graph.id
    assert isinstance(result["warnings"], list)
    assert result["auto_backup_version_id"] is None


@pytest.mark.django_db
def test_restore_version_round_trip_restores_agent_node(
    service, graph, agent_definition
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    version = service.save_version(graph, name="snap-with-agent")

    # Wipe the node so the graph is empty before restore
    graph.agent_node_list.all().delete()
    assert graph.agent_node_list.count() == 0

    service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    assert graph.agent_node_list.count() == 1
    restored_node = graph.agent_node_list.first()
    assert restored_node.agent_definition_id == agent_definition.id


# ---------------------------------------------------------------------------
# Group C: restore_version with missing dependencies — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_restore_version_with_missing_agent_definition_nulls_fk_and_warns(
    service, graph, agent_definition
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    # Save snapshot while the definition still exists — dependencies recorded
    version = service.save_version(graph, name="snap-agent-present")

    # AgentNode.agent_definition is SET_NULL, so the node survives the delete.
    # The snapshot still references the old id, so validate_dependencies puts
    # it in "missing" and the handler nulls the FK during restore.
    agent_definition.delete()

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    nulled = [w for w in result["warnings"] if w["type"] == "fk_nulled"]
    assert len(nulled) > 0
    assert graph.agent_node_list.count() == 1
    assert graph.agent_node_list.first().agent_definition_id is None


# ---------------------------------------------------------------------------
# Group D: backup flag — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_restore_version_with_backup_true_creates_backup_version(service, graph):
    version = service.save_version(graph, name="original")
    before_count = GraphVersion.objects.count()

    result = service.restore_version(
        version, backup=True, expected_save_version=graph.save_version
    )

    assert result["auto_backup_version_id"] is not None
    assert GraphVersion.objects.count() == before_count + 1
    backup = GraphVersion.objects.get(id=result["auto_backup_version_id"])
    assert backup.name.startswith("Before restore to '")


@pytest.mark.django_db
def test_restore_version_with_backup_fits_a_max_length_version_name(service, graph):
    long_name = "v" * GraphVersion._meta.get_field("name").max_length
    version = service.save_version(graph, name=long_name)

    result = service.restore_version(
        version, backup=True, expected_save_version=graph.save_version
    )

    backup = GraphVersion.objects.get(id=result["auto_backup_version_id"])
    assert len(backup.name) == GraphVersion._meta.get_field("name").max_length
    assert backup.name.startswith("Before restore to 'vvv")
    assert backup.name.endswith("…'")


@pytest.mark.django_db
def test_restore_version_with_backup_false_creates_no_backup(service, graph):
    version = service.save_version(graph, name="original")
    before_count = GraphVersion.objects.count()

    result = service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    assert GraphVersion.objects.count() == before_count
    assert result["auto_backup_version_id"] is None


# ---------------------------------------------------------------------------
# Group F: create_graph_from_version — DB tests
# ---------------------------------------------------------------------------


@pytest.mark.django_db
def test_create_graph_from_version_creates_new_graph_row(service, graph, default_org):
    version = service.save_version(graph, name="my-version")

    result = service.create_graph_from_version(version)

    assert result["created"] is True
    new_graph_id = result["graph_id"]
    assert new_graph_id != graph.id
    assert Graph.objects.filter(id=new_graph_id).exists()


@pytest.mark.django_db
def test_create_graph_from_version_uses_version_name(service, graph, default_org):
    version = service.save_version(graph, name="my-snapshot-name")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    new_name = f"{graph.name} from {version.name}"
    assert new_graph.name == new_name


@pytest.mark.django_db
def test_create_graph_from_version_appends_suffix_when_name_taken(
    service, graph, default_org
):
    version = service.save_version(graph, name=graph.name)

    result1 = service.create_graph_from_version(version)
    result2 = service.create_graph_from_version(version)

    new_graph1 = Graph.objects.get(id=result1["graph_id"])
    new_graph2 = Graph.objects.get(id=result2["graph_id"])
    # Name must differ from the source graph's name (suffix appended)
    assert new_graph1.name != new_graph2.name
    assert graph.name in new_graph1.name and graph.name in new_graph2.name


@pytest.mark.django_db
def test_create_graph_from_version_round_trips_agent_node(
    service, graph, agent_definition, default_org
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    version = service.save_version(graph, name="agent-snap")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    assert new_graph.agent_node_list.count() == 1
    assert new_graph.agent_node_list.first().agent_definition_id == agent_definition.id


@pytest.mark.django_db
def test_create_graph_from_version_with_missing_agent_definition_nulls_fk_and_warns(
    service, graph, agent_definition, default_org
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    version = service.save_version(graph, name="agent-snap")
    agent_definition.delete()

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    assert new_graph.agent_node_list.count() == 1
    assert new_graph.agent_node_list.first().agent_definition_id is None
    nulled = [w for w in result["warnings"] if w["type"] == "fk_nulled"]
    assert len(nulled) > 0


@pytest.mark.django_db
def test_create_graph_from_version_new_graph_has_no_versions(
    service, graph, default_org
):
    version = service.save_version(graph, name="snap")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    assert new_graph.versions.count() == 0


@pytest.mark.django_db
def test_create_graph_from_version_does_not_mutate_source_graph(
    service, graph, agent_definition, default_org
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    original_node_count = graph.agent_node_list.count()
    version = service.save_version(graph, name="snap")

    service.create_graph_from_version(version)

    graph.refresh_from_db()
    assert graph.agent_node_list.count() == original_node_count


@pytest.mark.django_db
def test_create_graph_from_version_copies_labels_from_source(
    service, graph, default_org
):
    from tables.models import Label

    label = Label.objects.create(name="urgent", org=default_org)
    graph.labels.set([label])

    version = service.save_version(graph, name="labelled-snap")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    new_graph_label_ids = set(new_graph.labels.values_list("id", flat=True))
    assert label.id in new_graph_label_ids


@pytest.mark.django_db
def test_create_graph_from_version_does_not_copy_tool_scope_labels(
    service, graph, default_org
):
    from tables.models import Label

    flow_label = Label.objects.create(
        name="flow-only", scope=Label.Scope.FLOW, org=default_org
    )
    tool_label = Label.objects.create(
        name="tool-only", scope=Label.Scope.TOOL, org=default_org
    )
    graph.labels.set([flow_label, tool_label])

    version = service.save_version(graph, name="mixed-scope-snap")

    result = service.create_graph_from_version(version)

    new_graph = Graph.objects.get(id=result["graph_id"])
    new_graph_label_ids = set(new_graph.labels.values_list("id", flat=True))
    assert flow_label.id in new_graph_label_ids
    assert tool_label.id not in new_graph_label_ids


# ---------------------------------------------------------------------------
# Group G: shared preparation across preview / restore / create-from-version
# ---------------------------------------------------------------------------


def _record_prepare_calls(service, monkeypatch):
    """Record a deep copy of every PreparedVersion `_prepare` returns, taken before the
    caller extends or remaps its warnings."""
    import copy

    recorded = []
    original_prepare = service._prepare

    def recording_prepare(version, *args):
        prepared = original_prepare(version, *args)
        recorded.append(copy.deepcopy(prepared))
        return prepared

    monkeypatch.setattr(service, "_prepare", recording_prepare)
    return recorded


@pytest.mark.django_db
def test_preview_restore_and_create_graph_prepare_the_same_result(
    service, graph, agent_definition, default_org, monkeypatch
):
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    version = service.save_version(graph, name="snap")
    agent_definition.delete()
    recorded = _record_prepare_calls(service, monkeypatch)

    preview = service.preview_version(version)
    service.create_graph_from_version(version)
    graph.refresh_from_db()
    service.restore_version(
        version, backup=False, expected_save_version=graph.save_version
    )

    assert len(recorded) == 3
    assert recorded[0] == recorded[1] == recorded[2]
    assert "node_authorship" in recorded[0].filtered_snapshot
    assert "node_last_edit" in recorded[0].filtered_snapshot
    assert preview["snapshot"] == {
        key: value
        for key, value in recorded[0].filtered_snapshot.items()
        if key not in ("node_authorship", "node_last_edit")
    }
    assert preview["warnings"] == list(recorded[0].filter_warnings)
    assert [warning["type"] for warning in preview["warnings"]] == ["fk_nulled"]


@pytest.mark.django_db
def test_restore_with_stale_save_version_fails_before_preparing(
    service, graph, agent_definition, monkeypatch
):
    from tables.exceptions import GraphSaveVersionConflictError
    from tables.models import AgentNode

    AgentNode.objects.create(
        graph=graph, node_name="an", agent_definition=agent_definition
    )
    version = service.save_version(graph, name="snap")
    graph.refresh_from_db()
    stale_save_version = graph.save_version - 1
    recorded = _record_prepare_calls(service, monkeypatch)

    with pytest.raises(GraphSaveVersionConflictError):
        service.restore_version(
            version, backup=False, expected_save_version=stale_save_version
        )

    assert recorded == []
    assert graph.agent_node_list.count() == 1
