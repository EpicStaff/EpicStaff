from django.conf import settings
from django.db import connection
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from tables.models.session_models import SessionPrincipal

from dashboard.models import DashboardSessionDailyStat
from dashboard.services.rollup import USER_NAME_LOCK


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def clear_deleted_user_email_from_session_stats(sender, instance, **kwargs):
    """Blank the email the session rollup stored as the name of a deleted user's rows.

    Past days are not rolled up again, so the name would otherwise outlive the account.
    The rows and their counts are kept. Only user-started rows carry an email: API key
    rows are named after the key, plugin rows after the plugin. Runs inside the deleting
    transaction, so a rolled-back deletion keeps the names.

    Takes `USER_NAME_LOCK` exclusively until that transaction ends, so it waits for a
    running rollup to commit and then blanks the rows that rollup wrote, and a rollup
    that starts later reads the email only after it has been cleared.
    """
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(%s)", [USER_NAME_LOCK])
    DashboardSessionDailyStat.objects.filter(
        source_kind=SessionPrincipal.ActionKind.USER,
        source_ref=str(instance.pk),
    ).update(source_name="")
