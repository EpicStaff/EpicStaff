from django.db import migrations, models


def delete_builtin_labels(apps, schema_editor):
    """Delete the org-less labels so the reverse can make org_id NOT NULL again.

    Through the ORM, not SQL: it removes the tool links and child labels first, which
    have no cascade in the database.
    """
    Label = apps.get_model("tables", "Label")
    Label.objects.filter(org__isnull=True).delete()
    # The deferred foreign-key checks of the delete must run now: PostgreSQL refuses the
    # ALTER TABLE that follows while they are pending.
    schema_editor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    schema_editor.execute("SET CONSTRAINTS ALL DEFERRED")


class Migration(migrations.Migration):
    """Allow a Tool label without an organization: a built-in label.

    0200 set NOT NULL on org_id with RunSQL only, so the model state already has it
    nullable; the check constraint keeps the guard for the other label trees.
    """

    dependencies = [
        ("tables", "0328_add_tools_transfer_job_main_entity"),
    ]

    operations = [
        migrations.RunSQL(
            sql="ALTER TABLE tables_label ALTER COLUMN org_id DROP NOT NULL;",
            reverse_sql="ALTER TABLE tables_label ALTER COLUMN org_id SET NOT NULL;",
        ),
        # Runs before the NOT NULL above on reverse.
        migrations.RunPython(migrations.RunPython.noop, delete_builtin_labels),
        migrations.AddConstraint(
            model_name="label",
            constraint=models.CheckConstraint(
                condition=models.Q(("org__isnull", False), ("scope", "tool"), _connector="OR"),
                name="label_org_required_unless_builtin_tool",
            ),
        ),
        migrations.AddConstraint(
            model_name="label",
            constraint=models.UniqueConstraint(
                condition=models.Q(("org__isnull", True), ("parent__isnull", False)),
                fields=("scope", "name", "parent"),
                name="unique_builtin_label_name_per_level",
            ),
        ),
        migrations.AddConstraint(
            model_name="label",
            constraint=models.UniqueConstraint(
                condition=models.Q(("org__isnull", True), ("parent__isnull", True)),
                fields=("scope", "name"),
                name="unique_builtin_top_level_label_name",
            ),
        ),
    ]
