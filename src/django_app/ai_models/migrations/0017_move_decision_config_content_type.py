"""Relabel the content type of tables.SystemOneConfig as ai_models.DecisionConfig, keeping its id.

Last-edit records and plugin ownership point at this row by id, so the row and its
permissions are renamed in place rather than recreated.
"""

from django.db import migrations

RELEASED = ("tables", "systemoneconfig", "system one config")
RENAMED = ("ai_models", "decisionconfig", "decision config")
PERMISSION_ACTIONS = ("add", "change", "delete", "view")


def _relabel(apps, source, target) -> None:
    source_app_label, source_model, _ = source
    target_app_label, target_model, target_verbose_name = target
    content_type_model = apps.get_model("contenttypes", "ContentType")
    moving = content_type_model.objects.filter(app_label=source_app_label, model=source_model).first()
    if moving is None:
        return
    # A migrate that stopped before this migration lets post_migrate create an empty row
    # under the new label; the old row wins because existing records point at its id.
    content_type_model.objects.filter(app_label=target_app_label, model=target_model).delete()
    moving.app_label = target_app_label
    moving.model = target_model
    moving.save(update_fields=["app_label", "model"])
    permission_model = apps.get_model("auth", "Permission")
    for action in PERMISSION_ACTIONS:
        permission_model.objects.filter(
            content_type_id=moving.pk, codename=f"{action}_{source_model}"
        ).update(codename=f"{action}_{target_model}", name=f"Can {action} {target_verbose_name}")


def move_content_type_to_ai_models(apps, schema_editor):
    _relabel(apps, RELEASED, RENAMED)


def move_content_type_back_to_tables(apps, schema_editor):
    _relabel(apps, RENAMED, RELEASED)


class Migration(migrations.Migration):
    dependencies = [
        ("ai_models", "0016_decisionconfig"),
        ("tables", "0324_move_decision_config_to_ai_models"),
        ("contenttypes", "0002_remove_content_type_name"),
        # The models whose rows a deleted duplicate content type cascades to.
        ("auth", "0012_alter_user_first_name_max_length"),
        ("rbac", "0004_resource_last_edit"),
        ("plugins", "0004_service_accounts_hooks_ownership_activity"),
    ]

    operations = [
        migrations.RunPython(move_content_type_to_ai_models, move_content_type_back_to_tables),
    ]
