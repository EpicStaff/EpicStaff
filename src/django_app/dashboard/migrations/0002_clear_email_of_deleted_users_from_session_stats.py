"""Blank the email of deleted accounts stored as the name of user rows in session statistics.

The rollup names a user row after the email on the session's principal, and accounts
deleted before their emails were cleared on deletion left them in rows of past days,
which are not rolled up again. A user row whose `source_ref` is empty (its sessions'
user is gone) or names no existing user belongs to a deleted account. The rows and
their counts are kept.
"""

from django.conf import settings
from django.db import migrations
from django.db.models import CharField
from django.db.models.functions import Cast

# `SessionPrincipal.ActionKind.USER`, stored as text in `source_kind`.
USER_SOURCE_KIND = "user"
# Must equal `dashboard.services.rollup.USER_NAME_LOCK`; copied so this migration does
# not depend on code that may change after it.
USER_NAME_LOCK = 0x64617368_6E616D65


def blank_source_name_of_deleted_users(apps, schema_editor) -> None:
    stat_model = apps.get_model("dashboard", "DashboardSessionDailyStat")
    user_model = apps.get_model(settings.AUTH_USER_MODEL)

    # A rollup that read a principal before the emails were cleared holds this lock in
    # shared mode until its rows are committed; waiting for it lets the update below
    # see those rows.
    schema_editor.execute("SELECT pg_advisory_xact_lock(%s)", [USER_NAME_LOCK])
    users_with_id_text = user_model._base_manager.annotate(id_text=Cast("pk", CharField()))
    existing_user_ids = users_with_id_text.values("id_text")
    # An empty `source_ref` never equals a user id, so this also covers rows whose
    # sessions had no user left when they were rolled up.
    named_user_rows = stat_model._base_manager.filter(source_kind=USER_SOURCE_KIND).exclude(
        source_name=""
    )
    named_user_rows.exclude(source_ref__in=existing_user_ids).update(source_name="")


class Migration(migrations.Migration):
    dependencies = [
        ("dashboard", "0001_initial"),
        ("tables", "0323_clear_email_of_deleted_users_from_session_principals"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # Going back cannot restore the emails: the accounts they belonged to are gone.
        migrations.RunPython(blank_source_name_of_deleted_users, migrations.RunPython.noop),
    ]
