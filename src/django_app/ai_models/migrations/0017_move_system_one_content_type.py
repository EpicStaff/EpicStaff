"""Relabel the content type of SystemOneConfig, which moved from tables to ai_models, keeping its id.

Last-edit records and plugin ownership point at this row by id, so the row is renamed in
place rather than recreated.
"""

from django.db import migrations

MOVED_MODEL_NAME = "systemoneconfig"


def _relabel(apps, from_app_label: str, to_app_label: str) -> None:
    content_type_model = apps.get_model("contenttypes", "ContentType")
    moving = content_type_model.objects.filter(app_label=from_app_label, model=MOVED_MODEL_NAME)
    if not moving.exists():
        return
    # A migrate that stopped before this migration lets post_migrate create an empty row
    # under the new label; the old row wins because existing records point at its id.
    content_type_model.objects.filter(app_label=to_app_label, model=MOVED_MODEL_NAME).delete()
    moving.update(app_label=to_app_label)


def move_content_type_to_ai_models(apps, schema_editor):
    _relabel(apps, "tables", "ai_models")


def move_content_type_back_to_tables(apps, schema_editor):
    _relabel(apps, "ai_models", "tables")


class Migration(migrations.Migration):
    dependencies = [
        ("ai_models", "0016_systemoneconfig"),
        ("tables", "0324_move_system_one_config_to_ai_models"),
        ("contenttypes", "0002_remove_content_type_name"),
        # The models whose rows a deleted duplicate content type cascades to.
        ("auth", "0012_alter_user_first_name_max_length"),
        ("rbac", "0004_resource_last_edit"),
        ("plugins", "0004_service_accounts_hooks_ownership_activity"),
    ]

    operations = [
        migrations.RunPython(move_content_type_to_ai_models, move_content_type_back_to_tables),
    ]
