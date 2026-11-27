import django.db.models.deletion
from django.db import migrations, models

OLD_PROVIDER = "localhost"
NEW_PROVIDER = "direct"


def _replace_provider(apps, old: str, new: str) -> None:
    # _base_manager: triggers in the recycle bin are renamed too, or a restore would bring
    # back a provider that no longer exists.
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    trigger_model._base_manager.filter(provider_type=old).update(provider_type=new)


def rename_localhost_provider_to_direct(apps, schema_editor):
    _replace_provider(apps, OLD_PROVIDER, NEW_PROVIDER)


def rename_direct_provider_to_localhost(apps, schema_editor):
    _replace_provider(apps, NEW_PROVIDER, OLD_PROVIDER)


class Migration(migrations.Migration):
    """The localhost webhook provider becomes the direct provider.

    A direct trigger is reached on the server's own public address, which is a deployment
    setting, so its config row keeps no settings of its own: `name` and `domain` go. Going
    back restores the columns but not what they held (`name` comes back empty).
    """

    dependencies = [
        ("tables", "0299_alter_secret_name"),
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
