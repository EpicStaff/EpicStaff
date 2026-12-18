"""agents 0025 turns each agent's and shared surface's single group into labels, and back.

Forward: an agent keeps its agent-scope group as a label (a binned agent too). A surface
gets a surface-scope label with the group's name, metadata and author; a group that only
surfaces used is deleted, one an agent also used stays. Backward: each agent and shared
surface gets its lowest-id label back as its group, a surface label mapped to the
top-level agent label of the same name (reused when it exists, created when missing).
Reversed further, past tables 0321, surface labels are deleted and nested agent labels
move to the top level.
"""

from datetime import UTC, datetime

import pytest
from django.db import connection
from django.db.migrations.executor import MigrationExecutor

# A parallel branch of the agents app stays applied while these tests move ours, so every
# target names it too: the historical models must match the columns the database has.
PARALLEL_BRANCH = ("agents", "0025_remove_agentdefinition_prompt_caching_enabled")
BEFORE = [("agents", "0024_agentdefinition_surface_labels"), PARALLEL_BRANCH]
BEFORE_SURFACE_LABELS = [("tables", "0320_remove_pythoncodetool_use_storage"), PARALLEL_BRANCH]
AFTER = [("agents", "0025_move_groups_to_labels"), PARALLEL_BRANCH]
BINNED_AT = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


def _migrate(targets):
    MigrationExecutor(connection).migrate(targets)
    return MigrationExecutor(connection).loader.project_state(targets).apps


def _migrate_to_leaves():
    # The test rows are flushed anyway; dropping their label links first lets the
    # suite's database upgrade again even when a test left it at 0024. A test that failed
    # before 0024 has no such tables.
    link_tables = {"agents_agentdefinition_labels", "agents_surface_labels"}
    with connection.cursor() as cursor:
        for table in link_tables & set(connection.introspection.table_names(cursor)):
            cursor.execute(f"DELETE FROM {table}")
    executor = MigrationExecutor(connection)
    executor.migrate(executor.loader.graph.leaf_nodes())


def _label_ids(item):
    return set(item.labels.values_list("id", flat=True))


@pytest.mark.django_db(transaction=True)
def test_groups_become_labels():
    try:
        old_apps = _migrate(BEFORE)
        org = old_apps.get_model("rbac", "Organization").objects.create(name="Groups Org")
        author = old_apps.get_model("tables", "User").objects.create(
            email="groups@migration.test", password="!"
        )
        old_label = old_apps.get_model("tables", "Label")
        shared_group = old_label.objects.create(org=org, scope="agent", name="Sales")
        surface_only_group = old_label.objects.create(
            org=org, scope="agent", name="Playbooks", metadata={"color": "red"}, created_by=author
        )
        old_agent = old_apps.get_model("agents", "AgentDefinition")
        agent_pk = old_agent.objects.create(org=org, name="closer", group=shared_group).pk
        binned_agent_pk = old_agent.objects.create(
            org=org, name="binned", group=shared_group, active=False, soft_deleted_at=BINNED_AT
        ).pk
        ungrouped_agent_pk = old_agent.objects.create(org=org, name="loner").pk
        old_surface = old_apps.get_model("agents", "Surface")
        sales_surface_pk = old_surface.objects.create(org=org, name="pitch", group=shared_group).pk
        playbook_surface_pk = old_surface.objects.create(
            org=org, name="playbook", group=surface_only_group
        ).pk

        new_apps = _migrate(AFTER)

        label = new_apps.get_model("tables", "Label")
        agent = new_apps.get_model("agents", "AgentDefinition")._base_manager
        surface = new_apps.get_model("agents", "Surface")._base_manager
        assert _label_ids(agent.get(pk=agent_pk)) == {shared_group.pk}
        assert _label_ids(agent.get(pk=binned_agent_pk)) == {shared_group.pk}
        assert _label_ids(agent.get(pk=ungrouped_agent_pk)) == set()
        assert list(
            surface.get(pk=sales_surface_pk).labels.values_list("org_id", "scope", "name")
        ) == [(org.pk, "surface", "Sales")]
        assert list(
            surface.get(pk=playbook_surface_pk).labels.values_list(
                "org_id", "scope", "name", "metadata", "created_by_id"
            )
        ) == [(org.pk, "surface", "Playbooks", {"color": "red"}, author.pk)]
        assert label.objects.filter(pk=shared_group.pk, scope="agent").exists()
        assert not label.objects.filter(pk=surface_only_group.pk).exists()
    finally:
        _migrate_to_leaves()


# Ends by migrating forward again: a database rolled back to 0024 must be able to
# upgrade once more without the label links the reverse left behind getting in the way.
@pytest.mark.django_db(transaction=True)
def test_reverse_gives_back_the_lowest_id_label_as_group_and_migrates_forward_again():
    try:
        new_apps = _migrate(AFTER)
        org = new_apps.get_model("rbac", "Organization").objects.create(name="Labels Org")
        label = new_apps.get_model("tables", "Label")
        first_agent_label = label.objects.create(org=org, scope="agent", name="Sales")
        second_agent_label = label.objects.create(
            org=org, scope="agent", name="Support", parent=first_agent_label
        )
        existing_surface_label = label.objects.create(org=org, scope="surface", name="Sales")
        new_surface_label = label.objects.create(org=org, scope="surface", name="Playbooks")
        agent = new_apps.get_model("agents", "AgentDefinition").objects.create(
            org=org, name="closer"
        )
        agent.labels.set([second_agent_label, first_agent_label])
        surface_model = new_apps.get_model("agents", "Surface")
        sales_surface = surface_model.objects.create(org=org, name="pitch")
        sales_surface.labels.set([existing_surface_label, new_surface_label])
        playbook_surface = surface_model.objects.create(org=org, name="playbook")
        playbook_surface.labels.set([new_surface_label])

        old_apps = _migrate(BEFORE)

        old_label = old_apps.get_model("tables", "Label")
        old_surfaces = old_apps.get_model("agents", "Surface").objects.filter(org_id=org.pk)
        assert (
            old_apps.get_model("agents", "AgentDefinition").objects.get(pk=agent.pk).group_id
            == first_agent_label.pk
        )
        assert old_surfaces.get(pk=sales_surface.pk).group_id == first_agent_label.pk
        playbooks_group = old_label.objects.get(org_id=org.pk, scope="agent", name="Playbooks")
        assert old_surfaces.get(pk=playbook_surface.pk).group_id == playbooks_group.pk
        assert old_label.objects.filter(org_id=org.pk, scope="agent").count() == 3

        flat_label = _migrate(BEFORE_SURFACE_LABELS).get_model("tables", "Label")
        assert set(
            flat_label.objects.filter(org_id=org.pk).values_list("scope", "name", "parent_id")
        ) == {
            ("agent", "Sales", None),
            ("agent", "Support", None),
            ("agent", "Playbooks", None),
        }

        upgraded_apps = _migrate(AFTER)
        upgraded_agent = upgraded_apps.get_model("agents", "AgentDefinition").objects.get(
            pk=agent.pk
        )
        assert first_agent_label.pk in _label_ids(upgraded_agent)
    finally:
        _migrate_to_leaves()
