"""Relabel the content types of the models that moved from tables to knowledge, keeping their ids.

Last-edit records, plugin ownership and recycle-bin authorship point at these rows by id, so
the rows are renamed in place rather than recreated.
"""

from django.db import migrations

MOVED_MODEL_NAMES = (
    "sourcecollection",
    "documentcontent",
    "documentmetadata",
    "baseragtype",
    "graphrag",
    "graphragdocument",
    "graphragindexconfig",
    "naiverag",
    "naiveragdocumentconfig",
    "naiveragchunk",
    "naiveragembedding",
    "naiveragpreviewchunk",
)


def _relabel(apps, from_app_label: str, to_app_label: str) -> None:
    content_type_model = apps.get_model("contenttypes", "ContentType")
    for model_name in MOVED_MODEL_NAMES:
        moving = content_type_model.objects.filter(app_label=from_app_label, model=model_name)
        if not moving.exists():
            continue
        # A migrate that stopped before this migration lets post_migrate create an empty row
        # under the new label; the old row wins because existing records point at its id.
        content_type_model.objects.filter(app_label=to_app_label, model=model_name).delete()
        moving.update(app_label=to_app_label)


def move_content_types_to_knowledge(apps, schema_editor):
    _relabel(apps, "tables", "knowledge")


def move_content_types_back_to_tables(apps, schema_editor):
    _relabel(apps, "knowledge", "tables")


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0001_initial"),
        ("tables", "0337_move_knowledge_models_to_knowledge_app"),
        ("contenttypes", "0002_remove_content_type_name"),
        # The models whose rows a deleted duplicate content type cascades to.
        ("auth", "0012_alter_user_first_name_max_length"),
        ("rbac", "0020_organizationconfig_retention_timezone"),
        ("plugins", "0026_merge_market_and_sandbox_bindings"),
    ]

    operations = [
        migrations.RunPython(move_content_types_to_knowledge, move_content_types_back_to_tables),
    ]
