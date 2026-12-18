from django.conf import settings
from django.db import transaction
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from loguru import logger

from tables.models.session_models import Session, SessionPrincipal
from tables.services.session_callbacks.service import TERMINAL_STATUSES
from tables.services.session_manager_service import SessionManagerService


def _stop_session_after_commit(session_id) -> None:
    """Call `SessionManagerService.stop_session` for `session_id`, logging rather than raising on failure."""
    try:
        SessionManagerService().stop_session(session_id=session_id)
        logger.info(f"Successfully executed stop_session for Session ID: {session_id}")
    except Exception as e:
        logger.error(f"Error stopping session {session_id} during deletion: {e}", exc_info=True)


@receiver(pre_delete, sender=Session)
def session_pre_delete_handler(sender, instance, **kwargs):
    """Schedule `stop_session` to run after the deleting transaction commits, whether the Session is deleted directly or via cascade (e.g. its parent Graph being deleted).

    A session that already finished has nothing running to stop, so nothing is published.
    """
    session_id = instance.pk
    if instance.status in TERMINAL_STATUSES:
        return
    logger.info(f"Triggered pre_delete signal for Session ID: {session_id}")
    transaction.on_commit(lambda: _stop_session_after_commit(session_id))


@receiver(pre_delete, sender=settings.AUTH_USER_MODEL)
def clear_deleted_user_email_from_session_principals(sender, instance, **kwargs):
    """Clear the email copied onto the principals of the sessions a deleted user started.

    The sessions are kept and their `user` link is set to NULL by the delete itself; the
    email copy would otherwise outlive the account on the session and every subgraph or
    child session its principal was copied to. Every principal kind that stores an email
    stores the user with it, so filtering on the user covers them all. Runs inside the
    deleting transaction, so a rolled-back deletion keeps the emails.
    """
    SessionPrincipal.objects.filter(user_id=instance.pk).update(email=None)
