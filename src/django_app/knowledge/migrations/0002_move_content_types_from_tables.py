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


# The models whose rows point at a content type with a CASCADE foreign key. `auth.Permission`
# is left out on purpose: the kept row already has its own permissions.
REFERENCING_MODELS = (
    ("rbac", "ResourceLastEdit"),
    ("plugins", "PluginOwnedResource"),
)


def _merge_duplicate_into_kept(apps, duplicate, kept) -> None:
    """Move the duplicate's references onto the kept content type, then delete the duplicate.

    Both referencing models are unique on `(content_type, object_id)`, so a reference whose
    object already has one under the kept id stays behind and goes with the duplicate.
    """
    for app_label, model_name in REFERENCING_MODELS:
        referencing_model = apps.get_model(app_label, model_name)
        object_ids_under_kept = referencing_model._base_manager.filter(
            content_type=kept
        ).values("object_id")
        referencing_model._base_manager.filter(content_type=duplicate).exclude(
            object_id__in=object_ids_under_kept
        ).update(content_type=kept)
    duplicate.delete()


def _relabel(apps, from_app_label: str, to_app_label: str) -> None:
    content_type_model = apps.get_model("contenttypes", "ContentType")
    for model_name in MOVED_MODEL_NAMES:
        kept = content_type_model.objects.filter(app_label=from_app_label, model=model_name).first()
        if kept is None:
            continue
        # A migrate that stopped before this migration lets post_migrate create a row under the
        # new label, and records created since may point at it. The old row wins because
        # existing records point at its id; the duplicate's records are moved onto it.
        duplicate = content_type_model.objects.filter(
            app_label=to_app_label, model=model_name
        ).first()
        if duplicate is not None:
            _merge_duplicate_into_kept(apps, duplicate=duplicate, kept=kept)
        content_type_model.objects.filter(pk=kept.pk).update(app_label=to_app_label)


def move_content_types_to_knowledge(apps, schema_editor):
    _relabel(apps, "tables", "knowledge")


def move_content_types_back_to_tables(apps, schema_editor):
    _relabel(apps, "knowledge", "tables")


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0001_initial"),
        ("tables", "0337_move_knowledge_models_to_knowledge_app"),
        ("contenttypes", "0002_remove_content_type_name"),
        # The models that hold a foreign key to a content type.
        ("auth", "0012_alter_user_first_name_max_length"),
        ("rbac", "0004_resource_last_edit"),
        ("plugins", "0004_service_accounts_hooks_ownership_activity"),
    ]

    operations = [
        migrations.RunPython(move_content_types_to_knowledge, move_content_types_back_to_tables),
    ]
