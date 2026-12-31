import pytest
from services.graph.storage_credentials_picker import pick_storage_credentials
from src.shared.models.storage_scope import StorageCredentials

READ_ACCOUNT = StorageCredentials(access_key="read", secret_key="r")
WRITE_ACCOUNT = StorageCredentials(access_key="write", secret_key="w")
ACCOUNTS = {"key-read": READ_ACCOUNT, "key-write": WRITE_ACCOUNT}


@pytest.mark.parametrize(
    ("access_key", "by_access_key", "expected"),
    [
        pytest.param("key-read", ACCOUNTS, READ_ACCOUNT, id="its-own-key"),
        pytest.param("key-write", ACCOUNTS, WRITE_ACCOUNT, id="another-key-another-account"),
        pytest.param(None, ACCOUNTS, None, id="no-key-no-storage"),
        pytest.param("key-unminted", ACCOUNTS, None, id="key-without-an-account"),
        pytest.param("key-read", {}, None, id="nothing-minted"),
    ],
)
def test_code_runs_only_with_the_account_of_its_own_access_key(access_key, by_access_key, expected):
    assert pick_storage_credentials(access_key, by_access_key) == expected
