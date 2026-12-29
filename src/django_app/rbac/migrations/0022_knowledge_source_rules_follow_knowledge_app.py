"""Point the knowledge source item rules at the knowledge app's SourceCollection, in state only.

The knowledge app took the collection table over without renaming it, so the foreign key
and its constraint stay as they are. This has to happen before tables drops the model from
its own state, hence `run_before`.
"""

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("knowledge", "0001_initial"),
        ("rbac", "0021_merge_20261216_0237"),
    ]

    run_before = [
        ("tables", "0338_move_knowledge_models_to_knowledge_app"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.AlterField(
                    model_name="roleknowledgesourceentitypermission",
                    name="source_collection",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.CASCADE,
                        related_name="role_entity_permissions",
                        to="knowledge.sourcecollection",
                    ),
                ),
            ],
            database_operations=[],
        ),
    ]
