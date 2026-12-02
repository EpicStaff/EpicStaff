"""What a storage write request may do with the org's storage recycle bin when it doesn't fit."""

from dataclasses import dataclass
from functools import partial

from django.db.models import Exists, F, OuterRef, QuerySet
from django.db.models.lookups import Exact
from rbac.access.entity_permissions.kinds import _MASK_ANNOTATION
from rbac.access.entity_permissions.registry import kind_for
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.access.principals import is_plugin_credential
from rbac.access.resolver import PermissionResolver
from rbac.models.api_key import ApiKey
from rbac.models.enums import Permission, ResourceType
from tables.models import StorageFile
from tables.services.storage_service.dataclasses import BinPurgeGrant, PurgedBinEntry
from tables.views.recycle_bin_mixins import request_actor

_resolver = PermissionResolver()
# What purging an entry asks of every row it takes: Delete, and View, so whoever causes
# the purge is told the name of every entry it took.
_PURGE = int(Permission.DELETE | Permission.READ)


def _entries_the_caller_may_purge(
    entity_permissions: EntityPermissionResolver, entries: QuerySet
) -> QuerySet:
    """Narrow top-level storage bin `entries` to those the caller holds View and Delete on,
    together with everything deleted with them, each judged as if restored."""
    taken_along = StorageFile.deleted_objects.filter(
        org_id=OuterRef("org_id"),
        soft_delete_batch=OuterRef("soft_delete_batch"),
        path__startswith=OuterRef("path"),
    )
    lacking = entity_permissions.with_actions(
        kind_for("file"), taken_along, include_binned=True
    ).exclude(Exact(F(_MASK_ANNOTATION).bitand(_PURGE), _PURGE))
    return entries.exclude(Exists(lacking))


@dataclass(frozen=True, slots=True)
class StorageBinPurgeAccess:
    """A write request's say over the destination org's storage bin, decided from its auth.

    A write that doesn't fit the quota purges the org's oldest bin entries only for a user
    session (`grant`), and only the entries that user holds View and Delete on, with
    everything deleted with them: purging can't be undone, so neither a role without
    that Delete nor a possibly leaked API key or plugin credential may cause one. Anyone
    else gets the 413, the entries they may not purge counted as used. Every purged entry
    is one the caller can view, so the response names each.

    Purging from the bin itself (its purge actions) stays superadmin-only; this is the
    one other way an entry leaves the bin for good.
    """

    grant: BinPurgeGrant | None

    @classmethod
    def for_request(cls, request, org_id: int) -> "StorageBinPurgeAccess":
        """Decide for an authenticated, authorized request writing into `org_id`.

        The caller must already be a member of `org_id` or a superadmin: the view's
        permission gate (or the cross-org superadmin check) has run before this.
        """
        # An API key or a plugin credential never purges.
        if isinstance(request.auth, ApiKey) or is_plugin_credential(request):
            return cls(grant=None)
        permissions = _resolver.resolve(user=request.user, org_id=org_id)
        # The resource-type gate first: without Delete on any file nothing is purgeable.
        if not permissions.can(ResourceType.FILES, Permission.DELETE):
            return cls(grant=None)
        entity_permissions = EntityPermissionResolver(permissions, org_id)
        return cls(
            grant=BinPurgeGrant(
                actor=request_actor(request),
                purgeable=partial(_entries_the_caller_may_purge, entity_permissions),
            )
        )

    def render(self, purged: list[PurgedBinEntry]) -> list[dict]:
        """The `recycle_bin_purged` list of the response."""
        return [{"name": entry.name, "size": entry.size} for entry in purged]
