"""Clear the email that deleted accounts left on the principals of their sessions.

Deleting a user sets `SessionPrincipal.user` to NULL but used to keep the copy of the
email, so it outlived the account, and every dashboard rollup copied it back into the
session statistics. A principal stores an email only together with its user, so a
principal with an email and no user belongs to a deleted account.
"""

from django.db import migrations


def clear_email_of_principals_without_user(apps, schema_editor) -> None:
    session_principal_model = apps.get_model("tables", "SessionPrincipal")
    principals_of_deleted_users = session_principal_model._base_manager.filter(
        user__isnull=True, email__isnull=False
    )
    principals_of_deleted_users.update(email=None)


class Migration(migrations.Migration):
    dependencies = [
        ("tables", "0322_move_realtime_models_to_realtime_app"),
    ]

    operations = [
        # Going back cannot restore the emails: the accounts they belonged to are gone.
        migrations.RunPython(clear_email_of_principals_without_user, migrations.RunPython.noop),
    ]
