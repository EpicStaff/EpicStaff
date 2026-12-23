from django.conf import settings
from storage_credentials.policies import build_temporary_policy
from storage_credentials.resource_names import org_storage_prefix
from tables.services.code_run_targets import CODE_RUN_TARGETS, storage_path_for_test_run
from tables.services.machine_file_access.file_access_entries import CompiledFileAccess

# Ids longer than any organization or run will have: rows that fit with them fit every
# real credential that holds only these rows.
_LONGEST_ID = 9_999_999_999


def assert_list_fits(access: CompiledFileAccess) -> None:
    """Refuse the entries of one list too long for one storage credential, when the list is saved.

    `access` is the list's resolved result as entries (`to_entries`), so a row closing an
    item inside an open folder counts as the Deny it becomes. Measured as the credential
    of a run holding only these entries, with the longest own folder a run has. A
    credential combining several lists that each fit can still be too long; that run is
    refused when it starts (`build_temporary_policy`).

    Raises:
        MachineFileAccessTooLargeError: The list does not fit.
        CredentialScopeValidationError: A path holds an IAM wildcard or policy variable.
    """
    longest_target_type = max(CODE_RUN_TARGETS, key=len)
    build_temporary_policy(
        settings.STORAGE_BUCKET_NAME,
        org_prefix=org_storage_prefix(_LONGEST_ID),
        access=access,
        own_folders={storage_path_for_test_run(longest_target_type, _LONGEST_ID)},
    )
