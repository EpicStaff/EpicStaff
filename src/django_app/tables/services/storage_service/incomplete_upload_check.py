"""Cut off organizations whose incomplete multipart uploads take them over their quota.

The parts of a multipart upload never completed take space, yet no object, listing or
bucket notification shows them, so they escape the file index and the quota. The store does
not refuse multipart uploads to a temporary account, and does not say who started an upload,
but revoking the account stops it from adding parts or completing one.

Manager asks for this check every few minutes (see `RecycleBinPurgeRequestConsumer`). Only
organizations with a temporary storage account not yet revoked are checked: run code is the
only writer that gets past the upload quota check. Every upload under the organization's
prefix counts, whoever started it, by the same rule the mint of a temporary account refuses
by (`is_over_quota` with `org_incomplete_uploads`). An app upload completing while the
organization is checked would count twice, as parts and as its new row, so an organization
over its quota is listed again and only the uploads seen both times count. An organization
still over its quota loses every temporary account (`revoke_for_organization`), which also
aborts the uploads in the runs' own folders; an upload in a shared folder is left to the
bucket's lifecycle rule.
"""

from storage_credentials.services.session_credential_service import (
    session_credential_service,
)
from tables.services.storage_service.base import StorageUnreachable
from tables.services.storage_service.quota import is_over_quota, org_incomplete_uploads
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
    first_listing = org_incomplete_uploads(org_id)
    if not first_listing or not is_over_quota(org_id, first_listing):
        return
    second_listing = org_incomplete_uploads(org_id)
    still_incomplete = {
        upload_id: size for upload_id, size in second_listing.items() if upload_id in first_listing
    }
    if not is_over_quota(org_id, still_incomplete):
        logger.info(
            "Org {} is no longer over its storage quota once uploads completed in between are "
            "left out",
            org_id,
        )
        return
    logger.warning(
        "Org {} is over its storage quota with {} bytes in incomplete uploads: revoking its "
        "runs' storage accounts",
        org_id,
        sum(still_incomplete.values()),
    )
    session_credential_service.revoke_for_organization(org_id)
