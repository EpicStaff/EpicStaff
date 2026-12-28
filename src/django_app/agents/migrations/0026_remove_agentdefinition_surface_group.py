from django.db import migrations


class Migration(migrations.Migration):

    dependencies = [
        ('agents', '0025_move_groups_to_labels'),
    ]

    operations = [
        migrations.RemoveConstraint(
            model_name='surface',
            name='surface_group_only_when_shared',
        ),
        migrations.RemoveField(
            model_name='agentdefinition',
            name='group',
        ),
        migrations.RemoveField(
            model_name='surface',
            name='group',
        ),
    ]
