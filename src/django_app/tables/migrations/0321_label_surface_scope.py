from django.db import migrations, models


def _restore_flat_agent_labels(apps, schema_editor):
    """Undo the scope split so the flat-agent constraint can be re-added.

    Surface labels have no scope to fall back to and are deleted (their links are
    dropped by the agents migrations first). Nested agent labels are moved to the top
    level; a name clash there fails the reverse loudly rather than merging labels.
    """
    Label = apps.get_model("tables", "Label")
    Label.objects.filter(scope="surface").delete()
    Label.objects.filter(scope="agent", parent__isnull=False).update(parent=None)
    # The delete and the update queue deferred FK checks on tables_label; Postgres refuses
    # the ALTER TABLE operations reversed after this one while they are pending.
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")


class Migration(migrations.Migration):
    """Add the `surface` label scope and allow nested agent labels."""

    dependencies = [
        ('tables', '0320_remove_pythoncodetool_use_storage'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='label',
            name='agent_label_has_no_parent',
        ),
        migrations.AlterField(
            model_name='label',
            name='scope',
            field=models.CharField(choices=[('flow', 'Flow'), ('tool', 'Tool'), ('agent', 'Agent'), ('surface', 'Surface')], db_index=True, default='flow', help_text='Which independent label tree this label belongs to: Flow, Tool, Agent or shared Surface labels. Trees never share instances, even with the same name/parent.', max_length=10),
        ),
        migrations.RunPython(migrations.RunPython.noop, _restore_flat_agent_labels),
    ]
