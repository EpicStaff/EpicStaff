"""tables 0329 lets a label have no organization only in the Tool scope (a built-in label).

The other label trees keep the guard the old NOT NULL gave them, and two seeding runs at
once cannot create the same built-in label twice.
"""

import pytest
from django.db import IntegrityError, connection, transaction
from django.db.migrations.executor import MigrationExecutor

from rbac.models import Organization
from tables.models.label_models import Label
from tables.models.python_models import PythonCode
from tools.models import PythonCodeTool


def _built_in(name, scope=Label.Scope.TOOL, parent=None) -> Label:
    return Label.objects.create(name=name, scope=scope, parent=parent, org=None)


@pytest.mark.django_db
def test_only_tool_labels_may_have_no_organization():
    built_in = _built_in("Storage")

    assert Label.objects.filter(id=built_in.id, org__isnull=True).exists()
    for scope in (Label.Scope.FLOW, Label.Scope.AGENT, Label.Scope.SURFACE):
        with pytest.raises(IntegrityError), transaction.atomic():
            _built_in("Storage", scope=scope)


@pytest.mark.django_db
def test_a_built_in_label_is_unique_by_name_and_parent():
    storage = _built_in("Storage")
    _built_in("Read", parent=storage)

    with pytest.raises(IntegrityError), transaction.atomic():
        _built_in("Storage")
    with pytest.raises(IntegrityError), transaction.atomic():
        _built_in("Read", parent=storage)


BEFORE = [("tables", "0328_add_tools_transfer_job_main_entity")]


@pytest.mark.django_db(transaction=True)
def test_the_reverse_deletes_built_in_labels_in_use_and_restores_not_null():
    try:
        organization = Organization.objects.create(name="Built-in labels reverse org")
        storage = _built_in("Storage")
        read = _built_in("Read", parent=storage)
        own = Label.objects.create(name="Billing", org=organization, scope=Label.Scope.TOOL)
        code = PythonCode.objects.create(code="def main(): return 1", entrypoint="main")
        tool = PythonCodeTool.objects.create(
            name="Reverse Tool", description="", python_code=code, org=None, built_in=True
        )
        tool.labels.set([storage, read, own])

        executor = MigrationExecutor(connection)
        executor.migrate(BEFORE)
        old_apps = MigrationExecutor(connection).loader.project_state(BEFORE).apps
        OldLabel = old_apps.get_model("tables", "Label")

        assert list(OldLabel.objects.values_list("id", flat=True)) == [own.id]
        assert list(tool.labels.values_list("id", flat=True)) == [own.id]
        with pytest.raises(IntegrityError), transaction.atomic():
            OldLabel.objects.create(name="Orphan", scope=Label.Scope.TOOL, org=None)
    finally:
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())
