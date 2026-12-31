"""What describes a recycle bin, and the bins other apps register from their `ready()`.

Loads no app's models, so an app can register its bin, and the presentation can read
the registered ones, without the services behind `registry.bin_resources()`.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from django.db.models import Model, Q, QuerySet
from rbac.models.enums import ResourceType
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.soft_delete import keeps_references as model_keeps_references

if TYPE_CHECKING:
    # presentation.py reads `registered_bins()`, so importing it for real would be a cycle.
    from tables.services.recycle_bin.presentation import BinPresentation


@dataclass(frozen=True)
class BinResource:
    """A recycle-bin root model.

    Attributes:
        name_field: The column a restore renames when the name is taken.
        org_field: The FK to the owning organization.
        resource_type: The RBAC resource the bin actions are checked against.
        also_taken: Rows outside the org whose names count as taken on restore
            (built-in tools are visible to every org).
        case_insensitive_names: Names are unique regardless of case ("Report"
            and "report" clash), so a restore compares them that way.
        owner_field: An FK to another recycle-bin root that owns the row (a
            surface's `owner_agent`). Restoring the owner brings the row back
            with it; restoring the row on its own while its owner is binned
            brings it back without an owner, or as `restore_without_owner` says.
        unique_names: False when the name isn't unique, so a restore never renames.
        slug_names: The name can't hold "#" (a webhook path, a secret name): a
            restore renames it to "name-2" instead of "name #2".
        before_restore: Frees unique values other than the name that a restore
            would collide on, or must not bring back unproven (a phone number its
            account no longer owns). Called with the root and its batch, inside the
            restore's transaction.
        after_restore: Reconnects what the restore can't bring back by itself
            (a webhook trigger's Telegram bots). Called with the restored root
            once the restore has committed.
        restore_without_owner: For a row that can't exist without its owner (a
            flow version): restoring it on its own while its owner is binned calls
            this instead of clearing the owner link. Called with the binned row,
            the restoring user, and the owners made earlier in the same request
            keyed by the binned owner's pk, inside the restore's transaction and
            after the owner is locked. It gives the row a live owner (a new one, or
            the one the dict holds for its binned owner, adding a new one to the
            dict) and a soft-delete batch of its own, and returns that owner.
        before_purge: Deletes, in bounded batches, rows the purge's one cascade
            would load all at once (a flow's sessions). Called with the root inside
            the purge's transaction, before the root is purged.
        names_from: For a model whose names live outside this database (a venv's are
            in the sandbox): the names of the given rows by pk, read in one call.
            Replaces `name_field` wherever the bin shows, searches or reports a name;
            `name_field` is then empty.
        free_names: Goes with `names_from`: frees the root's name, in place of the
            rename by `name_field`. Called with the root and its batch last in the
            restore's transaction, once the batch is live, so it may change what lives
            outside this database only when everything else succeeded. Returns the name
            the root comes back under and its old name when it renamed it.
    """

    model: type[Model]
    name_field: str
    org_field: str
    resource_type: ResourceType
    also_taken: Q | None = field(default=None)
    owner_field: str | None = field(default=None)
    case_insensitive_names: bool = field(default=False)
    unique_names: bool = field(default=True)
    slug_names: bool = field(default=False)
    before_restore: Callable[[Model, uuid.UUID], None] | None = field(default=None)
    after_restore: Callable[[Model], None] | None = field(default=None)
    restore_without_owner: Callable[[Model, Any, dict[int, Model]], Model] | None = field(
        default=None
    )
    before_purge: Callable[[Model], None] | None = field(default=None)
    names_from: Callable[[QuerySet], dict[int, str]] | None = field(default=None)
    free_names: Callable[[Model, uuid.UUID], tuple[str, str | None]] | None = field(default=None)

    def name_of(self, row: Model) -> str | None:
        """The name the bin shows for `row`."""
        if self.names_from is None:
            return getattr(row, self.name_field)
        return self.names_from(self.model.all_objects.filter(pk=row.pk)).get(row.pk)

    @property
    def keeps_references(self) -> bool:
        """Rows that link to a binned row keep the link, so a restore reconnects them."""
        return model_keeps_references(self.model)


@dataclass(frozen=True)
class RegisteredBin:
    """Another app's recycle bin: its resource, how its tab shows it, and where it empties.

    Attributes:
        empties_after: The key of the bin emptied, and purged for a plugin, just before
            this one (`empty_service.empty_order`).
        is_enabled: Whether "Empty bin" reaches this bin right now (`bin_is_enabled`).
            Asked on every empty, so it can follow a feature switch. A switched-off bin
            keeps its rows, and the retention purge, organization deletion and plugin
            purges still reach them.
    """

    resource: BinResource
    presentation: BinPresentation
    empties_after: str
    is_enabled: Callable[[], bool]


_registered_bins: dict[str, RegisteredBin] = {}


def _always_enabled() -> bool:
    return True


def register_bin(
    key: str,
    resource: BinResource,
    presentation: BinPresentation,
    *,
    empties_after: str,
    is_enabled: Callable[[], bool] = _always_enabled,
) -> None:
    """Give another app's model a recycle bin under `key`, called from the app's `ready()`.

    `is_enabled` decides whether "Empty bin" reaches it (see `RegisteredBin`); by default
    it always does.

    Raises:
        ValueError: `key` is a `RecycleBinSource`, or `empties_after` names no bin.
    """
    tables_keys = {source.value for source in RecycleBinSource}
    if key in tables_keys:
        raise ValueError(f"{key} is a bin of tables")
    if empties_after not in tables_keys and empties_after not in _registered_bins:
        raise ValueError(f"{empties_after} names no recycle bin")
    _registered_bins[key] = RegisteredBin(resource, presentation, empties_after, is_enabled)


def registered_bins() -> Mapping[str, RegisteredBin]:
    """The bins other apps registered, in registration order."""
    return MappingProxyType(_registered_bins)


def bin_is_enabled(key: str) -> bool:
    """Whether "Empty bin" reaches the bin under `key`. The bins of `tables` always are."""
    registered = _registered_bins.get(key)
    return registered is None or registered.is_enabled()
