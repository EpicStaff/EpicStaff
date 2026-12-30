"""Delete Python code that no tool or node owns.

Deleting a tool or a node never deleted its PythonCode until the cleanup on the owners'
post_delete (`tables/signals/python_code_signals.py`) existed, so rows from before it are
left. They run nowhere and nothing can reach them. The rule is that cleanup's
(`PythonCodeCleanupService.owned_by_any_owner`): a row is owned while any CASCADE reverse
relation points at it, a binned owner included. SET_NULL relations (`executions`) are an
audit trail, not an owner.
"""

from functools import reduce
from operator import or_

from django.db import migrations, models
from django.db.models import Q
from loguru import logger

BATCH_SIZE = 1000


def delete_orphaned_python_code(apps, schema_editor):
    python_code_model = apps.get_model("tables", "PythonCode")
    owned = reduce(
        or_,
        (
            Q(**{f"{relation.name}__isnull": False})
            for relation in python_code_model._meta.related_objects
            if getattr(relation, "on_delete", None) is models.CASCADE
        ),
    )
    # Historical models carry plain managers, so binned owners count too.
    orphaned = python_code_model.objects.exclude(owned).values_list("pk", flat=True)
    deleted = 0
    while True:
        batch = list(orphaned[:BATCH_SIZE])
        if not batch:
            break
        python_code_model.objects.filter(pk__in=batch).delete()
        deleted += len(batch)
    logger.info("Deleted {} PythonCode row(s) no tool or node owns", deleted)


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0341_pythoncode_venv_set_null"),
        ("tools", "0006_remove_tool_filter_presets"),
    ]

    operations = [
        migrations.RunPython(delete_orphaned_python_code, migrations.RunPython.noop),
    ]
