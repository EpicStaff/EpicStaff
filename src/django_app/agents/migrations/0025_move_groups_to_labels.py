from django.db import migrations


def move_groups_to_labels(apps, schema_editor):
    """Turn each agent's and shared surface's single group into a label.

    An agent keeps its agent-scope label. A surface gets a surface-scope label of the
    same name, metadata and author in the same org, since surface labels are their own
    tree now. An agent-scope label left with no agent afterwards was a surface-only
    group and is deleted.
    """
    AgentDefinition = apps.get_model("agents", "AgentDefinition")
    Surface = apps.get_model("agents", "Surface")
    Label = apps.get_model("tables", "Label")
    AgentLabel = AgentDefinition.labels.through
    SurfaceLabel = Surface.labels.through

    # The base managers include soft-deleted rows, so a restored item keeps its label.
    AgentLabel.objects.bulk_create(
        AgentLabel(agentdefinition_id=agent_id, label_id=group_id)
        for agent_id, group_id in AgentDefinition._base_manager.filter(
            group__isnull=False
        ).values_list("id", "group_id")
    )

    surface_groups = list(
        Surface._base_manager.filter(group__isnull=False).values_list("id", "group_id")
    )
    group_ids = {group_id for _, group_id in surface_groups}
    surface_label_id_by_group_id = {}
    for group in Label.objects.filter(id__in=group_ids):
        surface_label, _ = Label.objects.get_or_create(
            org_id=group.org_id,
            scope="surface",
            name=group.name,
            parent=None,
            defaults={"metadata": group.metadata, "created_by_id": group.created_by_id},
        )
        surface_label_id_by_group_id[group.id] = surface_label.id
    SurfaceLabel.objects.bulk_create(
        SurfaceLabel(surface_id=surface_id, label_id=surface_label_id_by_group_id[group_id])
        for surface_id, group_id in surface_groups
    )

    used_by_agents = set(
        AgentDefinition._base_manager.filter(group_id__in=group_ids).values_list(
            "group_id", flat=True
        )
    )
    Label.objects.filter(id__in=group_ids - used_by_agents, scope="agent").delete()


def move_labels_to_groups(apps, schema_editor):
    """Give each agent and shared surface its lowest-id label back as its group.

    A surface label is mapped to a top-level agent-scope label of the same name,
    created when missing. Any further labels are lost: the label links are deleted, so
    migrating forward again starts from the groups alone.
    """
    AgentDefinition = apps.get_model("agents", "AgentDefinition")
    Surface = apps.get_model("agents", "Surface")
    Label = apps.get_model("tables", "Label")

    first_label_id_by_agent_id = {}
    for agent_id, label_id in (
        AgentDefinition.labels.through.objects.filter(label__scope="agent")
        .order_by("label_id")
        .values_list("agentdefinition_id", "label_id")
    ):
        first_label_id_by_agent_id.setdefault(agent_id, label_id)
    for agent_id, label_id in first_label_id_by_agent_id.items():
        AgentDefinition._base_manager.filter(id=agent_id).update(group_id=label_id)

    first_label_by_surface_id = {}
    for surface_label in (
        Surface.labels.through.objects.filter(
            label__scope="surface", surface__owner_agent__isnull=True
        )
        .select_related("label")
        .order_by("label_id")
    ):
        first_label_by_surface_id.setdefault(surface_label.surface_id, surface_label.label)
    for surface_id, label in first_label_by_surface_id.items():
        group, _ = Label.objects.get_or_create(
            org_id=label.org_id,
            scope="agent",
            name=label.name,
            parent=None,
            defaults={"metadata": label.metadata, "created_by_id": label.created_by_id},
        )
        Surface._base_manager.filter(id=surface_id).update(group_id=group.id)

    AgentDefinition.labels.through.objects.all().delete()
    Surface.labels.through.objects.all().delete()


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0024_agentdefinition_surface_labels'),
    ]

    operations = [
        migrations.RunPython(move_groups_to_labels, move_labels_to_groups),
    ]
