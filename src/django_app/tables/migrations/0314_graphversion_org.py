import django.db.models.deletion
from django.db import migrations, models
from django.db.models import OuterRef, Subquery


def copy_org_from_flow(apps, schema_editor) -> None:
    """Set every version's org, binned ones included, to its flow's org in one UPDATE."""
    graph_model = apps.get_model("tables", "Graph")
    graph_version_model = apps.get_model("tables", "GraphVersion")
    graph_version_model._base_manager.update(
        org_id=Subquery(
            graph_model._base_manager.filter(pk=OuterRef("graph_id")).values("org_id")[:1]
        )
    )


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0016_secrets_update_permission"),
        ("tables", "0313_session_trigger_dispatch_root_session"),
    ]

    operations = [
        migrations.AddField(
            model_name="graphversion",
            name="org",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="rbac.organization",
            ),
        ),
        migrations.RunPython(copy_org_from_flow, migrations.RunPython.noop),
        migrations.AlterField(
            model_name="graphversion",
            name="org",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="rbac.organization",
            ),
        ),
    ]
