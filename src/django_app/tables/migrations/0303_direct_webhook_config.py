import django.db.models.deletion
from django.db import migrations, models

OLD_PROVIDER = "localhost"
NEW_PROVIDER = "direct"


def _replace_provider(apps, old: str, new: str) -> None:
    # _base_manager: triggers in the recycle bin are renamed too, or a restore would bring
    # back a provider that no longer exists.
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    trigger_model._base_manager.filter(provider_type=old).update(provider_type=new)


def _create_missing_config_rows(apps) -> None:
    # A trigger created by an import never got a config row. Without one a direct trigger
    # is not registered with the webhook service and has no address. A binned trigger's row
    # joins its recycle-bin batch, so restoring the trigger restores the row too.
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    config_model = apps.get_model("tables", "DirectWebhookConfig")
    triggers_without_config = trigger_model._base_manager.filter(
        provider_type=NEW_PROVIDER
    ).exclude(pk__in=config_model._base_manager.values("trigger_id"))
    config_model._base_manager.bulk_create(
        config_model(
            trigger_id=trigger.pk,
            active=trigger.active,
            soft_deleted_at=trigger.soft_deleted_at,
            soft_delete_batch=trigger.soft_delete_batch,
        )
        for trigger in triggers_without_config
    )


def rename_localhost_provider_to_direct(apps, schema_editor):
    _replace_provider(apps, OLD_PROVIDER, NEW_PROVIDER)
    _create_missing_config_rows(apps)


def rename_direct_provider_to_localhost(apps, schema_editor):
    _replace_provider(apps, NEW_PROVIDER, OLD_PROVIDER)


class Migration(migrations.Migration):
    """The localhost webhook provider becomes the direct provider.

    A direct trigger is reached on the server's own public address, which is a deployment
    setting, so its config row keeps no settings of its own: `name` and `domain` go. Going
    back restores the columns but not what they held (`name` comes back empty), and keeps
    the config rows this migration created for triggers that had none.
    """

    dependencies = [
        ("tables", "0302_classificationdecisiontablenode_fallback_llm_config"),
    ]

    operations = [
        migrations.RenameModel(
            old_name="LocalhostWebhookConfig",
            new_name="DirectWebhookConfig",
        ),
        migrations.RemoveConstraint(
            model_name="directwebhookconfig",
            name="tables_localhostwebhookconfig_soft_delete_consistency",
        ),
        migrations.RemoveField(
            model_name="directwebhookconfig",
            name="domain",
        ),
        # Gives `name` a default first, so that going back can re-add the column to a table
        # that has rows.
        migrations.AlterField(
            model_name="directwebhookconfig",
            name="name",
            field=models.CharField(default="", max_length=50),
        ),
        migrations.RemoveField(
            model_name="directwebhookconfig",
            name="name",
        ),
        migrations.AlterField(
            model_name="directwebhookconfig",
            name="trigger",
            field=models.OneToOneField(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="direct",
                to="tables.webhooktrigger",
            ),
        ),
        migrations.AddConstraint(
            model_name="directwebhookconfig",
            constraint=models.CheckConstraint(
                condition=models.Q(
                    models.Q(("active", True), ("soft_deleted_at__isnull", True)),
                    models.Q(("active", False), ("soft_deleted_at__isnull", False)),
                    _connector="OR",
                ),
                name="tables_directwebhookconfig_soft_delete_consistency",
            ),
        ),
        migrations.RunPython(
            rename_localhost_provider_to_direct, rename_direct_provider_to_localhost
        ),
        migrations.AlterField(
            model_name="webhooktrigger",
            name="provider_type",
            field=models.CharField(
                blank=True,
                choices=[("ngrok", "Ngrok"), ("direct", "Direct")],
                max_length=20,
                null=True,
            ),
        ),
    ]
