"""Cut off organizations whose incomplete multipart uploads take them over their quota.

The parts of a multipart upload never completed take space, yet no object, listing or
bucket notification shows them, so they escape the file index and the quota. The store does
not refuse multipart uploads to a temporary account, and does not say who started an upload,
but revoking the account stops it from adding parts or completing one.

Manager asks for this check every few minutes (see `IncompleteUploadCheckRequestConsumer`).
Only organizations with a temporary storage account not yet revoked are checked: run code is
the only writer that gets past the upload quota check. Every upload under the organization's
prefix counts in full, except one the app itself started, which counts only beyond the live
row at its path (`org_incomplete_upload_bytes`); the mint of a temporary account refuses by
the same rule.
An organization over its quota loses every temporary account (`revoke_for_organization`),
which also aborts the uploads in the runs' own folders; an upload in a shared folder is left
to the bucket's lifecycle rule.
"""

from storage_credentials.services.session_credential_service import (
    session_credential_service,
)
from tables.services.storage_service.base import StorageUnreachable
from tables.services.storage_service.quota import is_over_quota, org_incomplete_upload_bytes
from utils.logger import logger


def check_incomplete_uploads() -> None:
    """Revoke the temporary storage accounts of every organization that its incomplete
    multipart uploads take over its quota.

    One organization failing is logged and does not stop the others; the next check retries.
    The store being unreachable stops the whole check.
    """
    for org_id in session_credential_service.organizations_with_accounts():
        try:
            _check_organization(org_id)
        except StorageUnreachable as error:
            logger.warning("Incomplete upload check stopped: storage is unreachable: {}", error)
            return
        except Exception:
            logger.exception("Incomplete upload check failed for org {}", org_id)


def _check_organization(org_id: int) -> None:
    incomplete_upload_bytes = org_incomplete_upload_bytes(org_id)
    if not incomplete_upload_bytes or not is_over_quota(org_id, incomplete_upload_bytes):
        return
    logger.warning(
        "Org {} is over its storage quota with {} bytes in incomplete uploads: revoking its "
        "runs' storage accounts",
        org_id,
        incomplete_upload_bytes,
    )
    session_credential_service.revoke_for_organization(org_id)
