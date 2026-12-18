from src.shared.models import SessionData
from src.shared.models.storage_scope import StorageCredentials


def pick_storage_credentials(
    access_key: str | None,
    by_access_key: dict[str, StorageCredentials],
) -> StorageCredentials | None:
    """The account a piece of code runs with: the one minted for its `storage_access_key`.

    Django mints one account per distinct file access, keyed by its access key. Code
    without a key uses no storage and gets no account; code whose key got no account
    gets none either. There is no fallback to any other account.
    """
    if access_key is None:
        return None
    return by_access_key.get(access_key)


def storage_credentials_for(
    session_data: SessionData, access_key: str | None
) -> StorageCredentials | None:
    """`pick_storage_credentials` over the accounts of `session_data`."""
    return pick_storage_credentials(access_key, session_data.storage_credentials_by_access_key)
