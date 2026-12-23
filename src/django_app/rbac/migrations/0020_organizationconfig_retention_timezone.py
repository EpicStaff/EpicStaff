from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("rbac", "0019_organizationconfig_spend_limits"),
    ]

    operations = [
        migrations.AddField(
            model_name="organizationconfig",
            name="retention_timezone",
            field=models.CharField(blank=True, max_length=64, null=True),
        ),
    ]
