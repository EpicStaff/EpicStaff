from abc import ABC, abstractmethod
from dataclasses import dataclass

from django.db import models
from tables.services.machine_file_access.ceiling import DroppedFileAccess


@dataclass(frozen=True)
class _CopyResult:
    """The new row of a copy, and what the copy left out for the response to warn about.

    Attributes:
        instance: The new persisted row.
        dropped_file_access: File actions the copy did not carry over, because the
            copier does not hold them (`MachineFileAccessCeiling.held_subset`).
    """

    instance: models.Model
    dropped_file_access: tuple[DroppedFileAccess, ...] = ()


class BaseCopyService(ABC):
    """Base class for all entity copy services.

    Subclasses must implement the ``copy`` method which duplicates
    the given entity and returns the new persisted instance. A copy that can leave
    something out also overrides ``_copy_reporting`` and has ``copy`` return its
    instance.
    """

    @abstractmethod
    def copy(
        self,
        entity: models.Model,
        name: str | None = None,
        org_id: int | None = None,
        user=None,
    ) -> models.Model:
        """Duplicate `entity` and return the new row.

        `user` is the acting user: every row the copy creates is authored by it, and
        permission-gated references are re-bound only if it may use them.
        """

    def _copy_reporting(
        self,
        entity: models.Model,
        name: str | None = None,
        org_id: int | None = None,
        user=None,
    ) -> _CopyResult:
        """Duplicate `entity` as `copy` does; return the new row with what the copy left out."""
        return _CopyResult(self.copy(entity, name=name, org_id=org_id, user=user))
