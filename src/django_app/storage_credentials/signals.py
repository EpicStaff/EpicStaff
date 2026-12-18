"""Revoke the storage accounts that are deleted together with their owner.

A `TemporaryStorageAccount` row cascades away with its session, test run or realtime
chat. Every `revoke_for_*` path finds accounts through that owner, so once the owner is
gone nothing else would ask the storage backend to delete the service account, and it
would stay usable until it expires after `STORAGE_TEMP_CREDENTIALS_TTL_HOURS`.
"""

from django.db import transaction
from django.db.models import QuerySet
from django.db.models.signals import pre_delete
from django.dispatch import receiver
from loguru import logger

from storage_credentials.models import TemporaryStorageAccount
from storage_credentials.services.session_credential_service import session_credential_service


def _is_direct_account_delete(origin) -> bool:
    """Whether the delete started at the accounts themselves rather than at an owner.

    That is `SessionCredentialService._revoke_and_delete`, which deletes a row only after
    the backend confirmed its account is gone; revoking again would double every revoke.
    """
    if isinstance(origin, TemporaryStorageAccount):
        return True
    return isinstance(origin, QuerySet) and origin.model is TemporaryStorageAccount


@receiver(pre_delete, sender=TemporaryStorageAccount)
def revoke_account_deleted_with_its_owner(
    sender, instance: TemporaryStorageAccount, using: str, origin=None, **kwargs
) -> None:
    """Schedule the revoke of an account whose owner is being deleted, for after commit.

    The owner's organization is read now: the Collector sends every `pre_delete` before
    it deletes any row, so the owner still exists. The revoke runs after commit, so a
    delete that rolls back revokes nothing and the backend call never holds the delete's
    locks. One callback per account: it is registered at the savepoint the row is
    deleted in, so a rolled-back savepoint drops exactly its own revokes.
    """
    if _is_direct_account_delete(origin):
        return
    org_id = session_credential_service.org_id_of_account(instance.pk)
    if org_id is None:
        logger.error(
            "Cannot revoke temporary storage account {} deleted with its owner: the owner "
            "reaches no organization, so there are no credentials to revoke it with",
            instance.access_key,
        )
        return
    access_key = instance.access_key
    transaction.on_commit(
        lambda: session_credential_service.revoke_access_key(org_id, access_key),
        using=using,
        robust=True,
    )
