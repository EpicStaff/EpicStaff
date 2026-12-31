"""The recycle bin of venvs, registered into `tables.services.recycle_bin`.

A binned venv stays in the sandbox, in a scope of its own (`recycle_bin_scope`), so its
name, libraries and build are read from there: the binding holds none of them.
"""

import uuid

from django.db.models import QuerySet
from rbac.models.enums import ResourceType
from tables.exceptions import NotInRecycleBinError
from tables.services.recycle_bin.presentation import BinDetail, BinPresentation, DetailContext
from tables.services.recycle_bin.registration import BinResource
from tables.services.recycle_bin.sources import RecycleBinSource

from proxies.sandbox.models import SandboxVenvBinding
from proxies.sandbox.services import VenvService

# The API string of the bin (the list's source key, the frontend's RecycleBinSourceKey),
# so it never changes.
VENV_BIN = "venv"
# A purged venv clears the links of the code of binned tools, so the order is free; it
# sits with the tools it serves.
VENV_BIN_EMPTIES_AFTER = RecycleBinSource.PYTHON_TOOL


def _names(bindings: QuerySet) -> dict[int, str]:
    return VenvService().names_of(bindings)


def _restore_upstream(binding: SandboxVenvBinding, batch: uuid.UUID) -> tuple[str, str | None]:
    return VenvService().restore_upstream(binding)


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
)

VENV_BIN_PRESENTATION = BinPresentation(
    detail_fields=(),
    extra_details=venv_details,
    missing_custom_libraries=_missing_custom_libraries,
)
