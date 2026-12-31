"""The recycle bin of venvs, registered into `tables.services.recycle_bin`.

A binned venv stays in the sandbox, in a scope of its own (`recycle_bin_scope`), so its
name, libraries and build are read from there: the binding holds none of them.
"""

import uuid

from django.db.models import QuerySet
from rbac.models.enums import ResourceType
from tables.exceptions import NotInRecycleBinError
from tables.services.machine_file_access.ceiling import _ceiling_for_user
from tables.services.machine_file_access.tool_lock import PythonToolCodeLock
from tables.services.recycle_bin.presentation import BinDetail, BinPresentation, DetailContext
from tables.services.recycle_bin.registry import BinResource
from tables.services.recycle_bin.sources import RecycleBinSource

from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.services import VenvService

# The API string of the bin (the list's source key, the frontend's RecycleBinSourceKey),
# so it never changes.
VENV_BIN = "venv"
# A purged venv clears the links of the code of binned tools, so the order is free; it
# sits with the tools it serves.
VENV_BIN_EMPTIES_AFTER = RecycleBinSource.PYTHON_TOOL


_RESTORE_LOCKED = (
    "Code that runs in this virtual environment has file access you don't have, and "
    "restoring it would install its libraries again."
)


def _names(bindings: QuerySet) -> dict[int, str]:
    return VenvService().names_of(bindings)


def _restore_upstream(binding: SandboxVenvBinding, batch: uuid.UUID) -> tuple[str, str | None]:
    return VenvService().restore_upstream(binding)


def _assert_restore_may_install_libraries(user, org_id: int, binding: SandboxVenvBinding) -> None:
    """Ask of the restorer what changing the venv's libraries asks, when the restore builds it anew.

    The build installs what the custom libraries hold now, so it decides what code
    running in the venv executes, binned code included.

    Raises:
        MachineFileAccessDeniedError: The restorer lacks file access of that code (403).
    """
    PythonToolCodeLock(_ceiling_for_user(user, org_id))._assert_may_change_venv_libraries(
        binding,
        {"libs": VenvService().libs_installed_by_restore(binding)},
        read_current_libs=list,
        message=_RESTORE_LOCKED,
    )


def _remove_upstream(binding: SandboxVenvBinding) -> None:
    """Remove the venv upstream once its binding is locked and still in the bin.

    Locked first: a restore that commits in between would otherwise get back a binding
    whose venv is already gone. The lock is held until the purge commits.

    Raises:
        NotInRecycleBinError: The binding was restored meanwhile.
    """
    # A list, not exists(): the query must run to take the row lock.
    still_binned = list(
        SandboxVenvBinding.all_objects.select_for_update()
        .filter(pk=binding.pk, active=False)
        .values_list("pk", flat=True)
    )
    if not still_binned:
        raise NotInRecycleBinError()
    VenvService().remove_binned(binding)


def _missing_custom_libraries(ids: list[int]) -> dict[int, list[str]]:
    return VenvService().missing_custom_libraries(SandboxVenvBinding.all_objects.filter(pk__in=ids))


def venv_details(ids: list[int], context: DetailContext) -> dict[int, list[BinDetail]]:
    """The "Comes back" notice of each venv that installs a custom library deleted since."""
    return {
        binding_id: [
            BinDetail(
                label="Comes back",
                value=f"Without the custom libraries {', '.join(names)}: they were deleted.",
                format="notice",
            )
        ]
        for binding_id, names in context.missing_custom_libraries.items()
        if names
    }


VENV_BIN_RESOURCE = BinResource(
    SandboxVenvBinding,
    "",
    "org",
    ResourceType.VENVS,
    unique_names=False,
    names_from=_names,
    free_names=_restore_upstream,
    before_purge=_remove_upstream,
    _assert_may_restore_file_access=_assert_restore_may_install_libraries,
)

VENV_BIN_PRESENTATION = BinPresentation(
    detail_fields=(),
    extra_details=venv_details,
    missing_custom_libraries=_missing_custom_libraries,
)
