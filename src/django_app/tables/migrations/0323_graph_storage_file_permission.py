"""Turn a flow's attached files into its Flow files, and let nodes pick them.

`GraphStorageFile` is renamed `GraphStorageFilePermission` in place, so its rows stay; each
gets the bitmask `permissions` of the actions the flow may use on the file (filled by
`0324_flow_files_from_attachments`). Code, File Extractor and Audio nodes pick rows through
a many-to-many field per machine.
"""

import django.db.models.deletion
import django.db.models.expressions
from django.db import migrations, models


def _picks(machine: str) -> models.ManyToManyField:
    return models.ManyToManyField(
        blank=True,
        help_text=f"The rows of its flow's Flow files {machine} picks.",
        related_name="+",
        to="tables.graphstoragefilepermission",
    )


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0322_move_realtime_models_to_realtime_app"),
        ("tables", "0308_storage_file_permission_indexes"),
    ]

    operations = [
        migrations.RenameModel(old_name="GraphStorageFile", new_name="GraphStorageFilePermission"),
        migrations.AlterField(
            model_name="graphstoragefilepermission",
            name="graph",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="storage_file_permissions",
                to="tables.graph",
            ),
        ),
        migrations.AlterField(
            model_name="graphstoragefilepermission",
            name="storage_file",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="graph_permissions",
                to="tables.storagefile",
            ),
        ),
        migrations.AddField(
            model_name="graphstoragefilepermission",
            name="permissions",
            field=models.IntegerField(
                default=0,
                help_text="Bitmask of rbac Permission bits; only LIST, READ, UPDATE and DELETE.",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="graphstoragefilepermission",
            name="tables_graphstoragefile_soft_delete_consistency",
        ),
        migrations.AddConstraint(
            model_name="graphstoragefilepermission",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("active", True), ("soft_deleted_at__isnull", True)),
                    models.Q(("active", False), ("soft_deleted_at__isnull", False)),
                    _connector="OR",
                ),
                name="tables_graphstoragefilepermission_soft_delete_consistency",
            ),
        ),
        migrations.AddConstraint(
            model_name="graphstoragefilepermission",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    (
                        "permissions",
                        django.db.models.expressions.CombinedExpression(
                            models.F("permissions"), "&", models.Value(142)
                        ),
                    )
                ),
                name="graph_storage_file_permission_known_bits",
            ),
        ),
        migrations.AddField(
            model_name="pythonnode",
            name="graph_storage_file_permissions",
            field=_picks("this node's code"),
        ),
        migrations.AddField(
            model_name="webhooktriggernode",
            name="graph_storage_file_permissions",
            field=_picks("this node's code"),
        ),
        migrations.AddField(
            model_name="classificationdecisiontablenode",
            name="pre_graph_storage_file_permissions",
            field=_picks("this node's pre code"),
        ),
        migrations.AddField(
            model_name="classificationdecisiontablenode",
            name="post_graph_storage_file_permissions",
            field=_picks("this node's post code"),
        ),
        migrations.AddField(
            model_name="fileextractornode",
            name="graph_storage_file_permissions",
            field=_picks("this node"),
        ),
        migrations.AddField(
            model_name="audiotranscriptionnode",
            name="graph_storage_file_permissions",
            field=_picks("this node"),
        ),
    ]
