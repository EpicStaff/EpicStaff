"""Give every webhook trigger a fixed public id for its URL, and make paths unique per organization.

A trigger is reached at /webhooks/<public_id hex>/<path>. Every trigger that exists at this
upgrade, live or binned, also gets `legacy_path_route`: senders were given the old URL
/webhooks/<path> before URLs carried the trigger's id, so a live one keeps answering on it.
A binned trigger answers on nothing; restored, it answers on its old URL again unless the
restore hook drops the flag (its path was renamed, or a live trigger answers on that URL).
Paths were unique among live triggers across organizations until now, so the live ones
satisfy unique_live_legacy_webhook_path.

Each row is updated once, in a single statement: a second update of a row in the same
transaction queues its deferred foreign-key checks, and PostgreSQL refuses the ALTER TABLE
that follows while they are pending.

Cannot be reversed once two organizations hold a live trigger with the same path: the
server-wide unique_live_webhook_path it replaces cannot be created again. The reverse
refuses, naming the paths, before it changes anything.
"""

import uuid

from django.db import migrations, models
from django.db.migrations.exceptions import IrreversibleError
from django.db.models import Count


def refuse_reverse_while_organizations_share_a_live_path(apps, schema_editor):
    """Name the live paths more than one trigger holds; the old constraint would refuse them."""
    trigger_model = apps.get_model("tables", "WebhookTrigger")
    shared_paths = sorted(
        trigger_model._base_manager.filter(active=True)
        .values("path")
        .annotate(trigger_count=Count("pk"))
        .filter(trigger_count__gt=1)
        .values_list("path", flat=True)
    )
    if shared_paths:
        raise IrreversibleError(
            "Cannot reverse tables 0301: more than one organization has a live webhook "
            "trigger on each of these paths, and the server-wide unique path it would "
            f"restore forbids that: {', '.join(shared_paths)}. Rename or bin all but one "
            "trigger on each path first."
        )


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0300_direct_webhook_config"),
    ]

    operations = [
        migrations.AddField(
            model_name="webhooktrigger",
            name="legacy_path_route",
            field=models.BooleanField(default=False, editable=False),
        ),
        # Nullable first: a column default would be evaluated once and give every
        # existing row the same id.
        migrations.AddField(
            model_name="webhooktrigger",
            name="public_id",
            field=models.UUIDField(editable=False, null=True),
        ),
        # gen_random_uuid() is built into PostgreSQL 13 and later. crewdb runs
        # PostgreSQL 15 (ankane/pgvector v0.5.1), and Django 5.1 supports nothing
        # older than 13.
        migrations.RunSQL(
            "UPDATE tables_webhooktrigger SET legacy_path_route = true, public_id = gen_random_uuid()",
            migrations.RunSQL.noop,
        ),
        migrations.RemoveConstraint(
            model_name="webhooktrigger",
            name="unique_live_webhook_path",
        ),
        migrations.AddConstraint(
            model_name="webhooktrigger",
            constraint=models.UniqueConstraint(
                condition=models.Q(("active", True)),
                fields=("org", "path"),
                name="unique_live_webhook_path_per_org",
            ),
        ),
        migrations.AddConstraint(
            model_name="webhooktrigger",
            constraint=models.UniqueConstraint(
                condition=models.Q(("active", True), ("legacy_path_route", True)),
                fields=("path",),
                name="unique_live_legacy_webhook_path",
            ),
        ),
        migrations.AlterField(
            model_name="webhooktrigger",
            name="public_id",
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        # Last, so that reversing runs it first, before anything has changed.
        migrations.RunPython(
            migrations.RunPython.noop, refuse_reverse_while_organizations_share_a_live_path
        ),
    ]
