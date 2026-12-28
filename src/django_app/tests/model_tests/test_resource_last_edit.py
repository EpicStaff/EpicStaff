import pytest
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from agents.models import AgentDefinition
from rbac.authorship import record_last_edit, record_last_edits
from rbac.models import ResourceLastEdit
from tables.models import Graph, GraphNote
from tables.models.graph_models import PythonNode, StartNode
from tables.models.python_models import PythonCode
from tools.models import PythonCodeTool

from tests.rbac_cross_org_fixtures import *  # noqa: F401,F403


@pytest.fixture
def editor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="last-editor@example.com", password="StrongPass123!"
    )


@pytest.fixture
def other_editor(db, django_user_model):
    return django_user_model.objects.create_user(
        email="other-last-editor@example.com", password="StrongPass123!"
    )


@pytest.fixture
def acme_graph(acme):
    return Graph.objects.create(name="last-edit-flow", org=acme)


def _last_edit_of(instance) -> ResourceLastEdit:
    return ResourceLastEdit.objects.get(
        content_type=ContentType.objects.get_for_model(instance), object_id=instance.pk
    )


def _author_id(instance) -> int | None:
    return type(instance)._base_manager.values_list("created_by_id", flat=True).get(pk=instance.pk)


@pytest.mark.django_db
def test_batch_record_accepts_same_instance_twice(acme_graph, editor):
    record_last_edits([acme_graph, acme_graph], editor)

    assert _last_edit_of(acme_graph).edited_by_id == editor.id


@pytest.mark.django_db
def test_record_never_changes_who_authored_the_resource(acme, editor, other_editor):
    authored_graph = Graph.objects.create(name="authored-flow", org=acme, created_by=other_editor)
    unauthored_note = GraphNote.objects.create(graph=authored_graph, content="note")

    record_last_edits([authored_graph, unauthored_note], editor)

    assert _author_id(authored_graph) == other_editor.id
    assert _author_id(unauthored_note) is None
    assert _last_edit_of(authored_graph).edited_by_id == editor.id
    assert _last_edit_of(unauthored_note).edited_by_id == editor.id


@pytest.mark.django_db
def test_built_in_tool_is_never_recorded(acme, editor):
    code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
    built_in = PythonCodeTool.objects.create(
        name="shared-tool", description="", python_code=code, built_in=True
    )
    custom = PythonCodeTool.objects.create(
        name="own-tool", description="", python_code=code, org=acme
    )

    record_last_edits([built_in, custom], editor)

    assert not ResourceLastEdit.objects.filter(object_id=built_in.pk).exists()
    assert _last_edit_of(custom).edited_by_id == editor.id


@pytest.mark.django_db
def test_purging_resource_deletes_its_last_edit(acme, editor):
    definition = AgentDefinition.objects.create(org=acme, name="agent-with-last-edit")
    record_last_edit(definition, editor)

    # Delete only moves it to the recycle bin, where it keeps its last edit until purged.
    definition.delete()
    assert ResourceLastEdit.objects.exists()

    definition.purge()

    assert not ResourceLastEdit.objects.exists()


@pytest.mark.django_db
def test_deleting_graph_deletes_last_edits_of_its_nodes(acme_graph, python_code, editor):
    note = GraphNote.objects.create(graph=acme_graph, content="note")
    python_node = PythonNode.objects.create(graph=acme_graph, python_code=python_code)
    start_node = StartNode.objects.create(graph=acme_graph, variables={})
    record_last_edits([acme_graph, note, python_node, start_node], editor)

    Graph.all_objects.filter(pk=acme_graph.pk).delete()

    assert not ResourceLastEdit.objects.exists()


@pytest.mark.django_db
def test_deleting_editor_keeps_last_edit_time(acme_graph, editor):
    edited_at = timezone.now()
    record_last_edit(acme_graph, editor, edited_at=edited_at)

    editor.delete()

    last_edit = _last_edit_of(acme_graph)
    assert last_edit.edited_by_id is None
    assert last_edit.edited_at == edited_at
