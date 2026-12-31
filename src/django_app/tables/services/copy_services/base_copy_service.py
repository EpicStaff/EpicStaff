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
            copier does not hold them (`MachineFileAccessCeiling._held_subsets`).
    """

    instance: models.Model
    dropped_file_access: tuple[DroppedFileAccess, ...] = ()


class BaseCopyService(ABC):
    """Base class for all entity copy services.

    Subclasses implement ``copy``, which duplicates the given entity and returns the new
    persisted row with what the copy left out.
    """

    @abstractmethod
    def copy(
        self,
        entity: models.Model,
        name: str | None = None,
        org_id: int | None = None,
        user=None,
    ) -> _CopyResult:
        """Duplicate `entity`; return the new row and what the copy left out.

        `user` is the acting user: every row the copy creates is authored by it, and
        permission-gated references are re-bound only if it may use them.
        """
