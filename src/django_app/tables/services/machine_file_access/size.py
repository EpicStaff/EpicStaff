from django.conf import settings
from storage_credentials.policies import build_temporary_policy
from storage_credentials.resource_names import org_storage_prefix
from tables.services.code_run_targets import CODE_RUN_TARGETS, storage_path_for_test_run
from tables.services.machine_file_access.compiler import CompiledFileAccess

# Ids longer than any organization or run will have: a list that fits with them fits every
# real credential that holds only this list.
_LONGEST_ID = 9_999_999_999


def assert_list_fits(access: CompiledFileAccess) -> None:
    """Refuse a file access list too long for one storage credential, when it is saved.

    Measured as the credential of a run holding only this list, with the longest own
    folder a run has. A credential combining several lists that each fit can still be
    too long; that run is refused when it starts (`build_temporary_policy`).

    Raises:
        MachineFileAccessTooLargeError: The list does not fit.
        CredentialScopeValidationError: A path holds an IAM wildcard or policy variable.
    """
    org_prefix = org_storage_prefix(_LONGEST_ID)
    longest_target_type = max(CODE_RUN_TARGETS, key=len)
    build_temporary_policy(
        settings.STORAGE_BUCKET_NAME,
        access=CompiledFileAccess(
            entries=tuple(
                entry.model_copy(update={"path": f"{org_prefix}/{entry.path}"})
                for entry in access.entries
            )
        ),
        own_folders={f"{org_prefix}/{storage_path_for_test_run(longest_target_type, _LONGEST_ID)}"},
    )
