"""The models that have a recycle bin, and how to name and scope their rows.

Adding a resource to the recycle bin, and the test that fails if a step is missed:

1. Model: add SoftDeleteMixin with its three managers (caught by
   test_soft_delete_managers.py) and run `make django-makemigrations` by hand: no
   test or CI job catches a missing migration. Decide `soft_delete_keeps_references`:
   True when other rows keep their link to it while it's binned (a secret), so a
   restore reconnects them. The cost: every writable PrimaryKeyRelatedField pointing
   at the model must become a KeptLinkPrimaryKeyRelatedField or get an EXEMPT entry,
   caught by test_kept_reference_coverage.py.
2. Registry: a RecycleBinSource member (sources.py), and a BinResource under it in
   `bin_resources()` below. A model of another app is registered from that app's
   `ready()` with `register_bin` instead, under a key of its own, with its
   presentation and its place in the empty order (steps 3 and 5).
3. Presentation: a BinPresentation in `presentation.bin_presentations()` under the
   same key, even with no contents. Caught by
   test_recycle_bin_api.py::test_every_bin_resource_has_a_presentation. Each
   ContentSource gives its rows' ResourceType, a DetailField naming an item of
   another type sets `names`, and an extra-details builder asks
   `DetailContext.can_read` before naming one (`presentation.may_read` says when
   the bin may). A text DetailField whose path crosses a relation
   without `names` fails
   test_recycle_bin_contents_access.py::test_every_related_detail_line_says_what_it_names
   unless it's the item's own data in OWN_RELATED_PATHS there.
4. Viewset: RecycleBinActionsMixin, `recycle_bin_resource_key` and
   RECYCLE_BIN_ACTION_MAP in its `rbac_action_map`. The map has no purge entries:
   the mixin gates the purges as superadmin-only. Add it to WIRED_VIEWSETS and a
   BinCase to CASES in test_recycle_bin_api.py: test_every_bin_resource_has_a_viewset
   and test_every_bin_resource_has_a_lifecycle_case fail until you do, and the
   cases then run the restore, purge and cross-org checks (and, in
   test_recycle_bin_deleted_by.py, the "Deleted by" checks). The mixin's
   perform_destroy records who deleted the row; a destroy that bypasses it, or
   any other delete path (a bulk delete, a service), calls
   deleting.move_to_recycle_bin instead of `delete()`. When the bin actions live on
   a viewset of their own (flow versions), the viewset that reads and deletes the
   rows gets RecycleBinDestroyMixin, so its DELETE still records the deleter.
5. Empty order: the key in `empty_service.TABLES_EMPTY_ORDER`. Caught by
   test_recycle_bin_empty.py::test_empty_names_every_bin_the_registry_has.
6. Frontend: the key in RecycleBinSourceKey and the maps in
   frontend/src/app/features/recycle-bin/constants (source path and kind, tab).
   The TypeScript build fails on a map that misses it.
7. Plugin ownership: registering a bin resource makes its model plugin-ownable
   (`plugins/ownership/ownership_recorder.ownable_models()`), unless it's listed in
   NOT_OWNABLE_BIN_MODELS there, as a row that only belongs to another root is.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from functools import cache
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from django.db.models import Model, Q, QuerySet
from rbac.models.enums import ResourceType
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.soft_delete import keeps_references as model_keeps_references

if TYPE_CHECKING:
    from tables.services.recycle_bin.presentation import BinPresentation


@dataclass(frozen=True)
class BinResource:
    """A recycle-bin root model.

    Attributes:
        name_field: The column a restore renames when the name is taken.
        org_field: The FK to the owning organization.
        resource_type: The RBAC resource the bin actions are checked against. When
            `model` takes per-item rules, the bin also lists and restores a row only
            for a caller who could View it were it restored (RecycleBinActionsMixin).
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
        _assert_may_restore_trigger_nodes: What a restore that brings trigger nodes
            back or live asks of the caller, called with the user, the org id and the
            root; None asks what copying a flow with trigger nodes asks
            (`TriggerNodeAccess.assert_user_may_recreate`).
        _assert_may_restore_file_access: What the file access a restore gives back
            asks of the caller (ADR-0008), called with the user, the org id and the
            binned root before restoring; None when the restore gives no machine file
            access back.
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
    _assert_may_restore_trigger_nodes: Callable[[object, int, Model], None] | None = field(
        default=None
    )
    _assert_may_restore_file_access: Callable[[object, int, Model], None] | None = field(
        default=None
    )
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
    from tables.services.recycle_bin.presentation import bin_presentations

    tables_keys = {source.value for source in RecycleBinSource}
    if key in tables_keys:
        raise ValueError(f"{key} is a bin of tables")
    if empties_after not in tables_keys and empties_after not in _registered_bins:
        raise ValueError(f"{empties_after} names no recycle bin")
    _registered_bins[key] = RegisteredBin(resource, presentation, empties_after, is_enabled)
    bin_resources.cache_clear()
    bin_presentations.cache_clear()


def registered_bins() -> Mapping[str, RegisteredBin]:
    """The bins other apps registered, in registration order."""
    return MappingProxyType(_registered_bins)


def bin_is_enabled(key: str) -> bool:
    """Whether "Empty bin" reaches the bin under `key`. The bins of `tables` always are."""
    registered = _registered_bins.get(key)
    return registered is None or registered.is_enabled()


@cache
def bin_resources() -> dict[str, BinResource]:
    """Every recycle-bin resource, keyed by the name the bin API uses."""
    from agents.models import AgentDefinition, Surface
    from knowledge.models import SourceCollection
    from tables.graph_versioning.bin_restore import restore_version_into_new_flow
    from tables.models import (
        Graph,
        GraphVersion,
        KeyValueTable,
        Secret,
        WebhookTrigger,
    )
    from tables.services.machine_file_access.default_surfaces import (
        _assert_restore_may_give_back_file_access,
    )
    from tables.services.recycle_bin.purge_hooks import delete_flow_sessions
    from tables.services.recycle_bin.restore_hooks import (
        end_old_url_unless_still_its_own,
        register_telegram_bots,
    )
    from tables.services.trigger_nodes import trigger_node_access
    from tools.models import McpTool, PythonCodeTool

    return {
        RecycleBinSource.FLOW: BinResource(
            Graph,
            "name",
            "org",
            ResourceType.FLOWS,
            before_purge=delete_flow_sessions,
            _assert_may_restore_trigger_nodes=trigger_node_access._assert_may_restore_flow,
        ),
        # Version names repeat within a flow ("Before release"), so a restore never renames.
        RecycleBinSource.FLOW_VERSION: BinResource(
            GraphVersion,
            "name",
            "org",
            ResourceType.FLOWS,
            owner_field="graph",
            unique_names=False,
            # A version can't exist without its flow.
            restore_without_owner=restore_version_into_new_flow,
        ),
        RecycleBinSource.PYTHON_TOOL: BinResource(
            PythonCodeTool, "name", "org", ResourceType.TOOLS, also_taken=Q(built_in=True)
        ),
        RecycleBinSource.MCP_TOOL: BinResource(McpTool, "name", "org", ResourceType.TOOLS),
        RecycleBinSource.AGENT: BinResource(
            AgentDefinition,
            "name",
            "org",
            ResourceType.AGENTS,
            _assert_may_restore_file_access=_assert_restore_may_give_back_file_access,
        ),
        RecycleBinSource.SURFACE: BinResource(
            Surface,
            "name",
            "org",
            ResourceType.SURFACES,
            owner_field="owner_agent",
            _assert_may_restore_file_access=_assert_restore_may_give_back_file_access,
        ),
        RecycleBinSource.KEY_VALUE_TABLE: BinResource(
            KeyValueTable, "name", "org", ResourceType.KEY_VALUE_TABLES, case_insensitive_names=True
        ),
        RecycleBinSource.COLLECTION: BinResource(
            SourceCollection, "collection_name", "org", ResourceType.KNOWLEDGE_SOURCES
        ),
        # validate_secret_name rejects "#".
        RecycleBinSource.SECRET: BinResource(
            Secret, "name", "org", ResourceType.SECRETS, slug_names=True
        ),
        RecycleBinSource.WEBHOOK_TRIGGER: BinResource(
            WebhookTrigger,
            "path",
            "org",
            ResourceType.WEBHOOKS,
            slug_names=True,
            before_restore=end_old_url_unless_still_its_own,
            after_restore=register_telegram_bots,
            _assert_may_restore_trigger_nodes=(
                trigger_node_access._assert_may_restore_webhook_trigger
            ),
        ),
        **{key: registered.resource for key, registered in _registered_bins.items()},
    }


def bin_resource_for(model: type[Model]) -> BinResource:
    """The resource for `model`. Raises LookupError for a model without a recycle bin."""
    for resource in bin_resources().values():
        if resource.model is model:
            return resource
    raise LookupError(f"{model.__name__} has no recycle bin")
