"""Empty an organization's whole recycle bin: every type, a slice per request."""

import time
from dataclasses import dataclass, field

from tables.services.recycle_bin.bin_service import RecycleBinService
from tables.services.recycle_bin.bulk_results import BulkFailure, BulkPurgeResult
from tables.services.recycle_bin.bulk_service import RecycleBinBulkService
from tables.services.recycle_bin.registration import bin_is_enabled, registered_bins
from tables.services.recycle_bin.registry import bin_resources
from tables.services.recycle_bin.sources import RecycleBinSource
from tables.services.storage_service import get_storage_manager
from tables.services.storage_service.recycle_bin import StorageRecycleBinService

#: The order the bin's tabs show the bins of `tables`, with flow versions right after flows:
#: purging a flow deletes its versions, binned ones too, in the same cascade, so only versions
#: of live flows are left to purge one by one. Must name every `RecycleBinSource` (a test checks
#: it against the registry); `empty_order()` adds the registered bins.
TABLES_EMPTY_ORDER = (
    RecycleBinSource.FLOW,
    RecycleBinSource.FLOW_VERSION,
    RecycleBinSource.AGENT,
    RecycleBinSource.SURFACE,
    RecycleBinSource.PYTHON_TOOL,
    RecycleBinSource.MCP_TOOL,
    RecycleBinSource.STORAGE,
    RecycleBinSource.COLLECTION,
    RecycleBinSource.DECISION_CONFIG,
    RecycleBinSource.LLM_CONFIG,
    RecycleBinSource.EMBEDDING_CONFIG,
    RecycleBinSource.KEY_VALUE_TABLE,
    RecycleBinSource.SECRET,
    RecycleBinSource.WEBHOOK_TRIGGER,
)
#: How long one request purges for, well inside a proxy's timeout; the client calls again
#: while items remain. Each item commits on its own, so a cut-off call loses nothing.
EMPTY_TIME_BUDGET_SECONDS = 20


def empty_order() -> tuple[str, ...]:
    """Every bin in the order the bin empties them: each registered bin after its `empties_after`."""
    order: list[str] = list(TABLES_EMPTY_ORDER)
    for key, registered in registered_bins().items():
        order.insert(order.index(registered.empties_after) + 1, key)
    return tuple(order)


def _served_order() -> tuple[str, ...]:
    """`empty_order()` without the switched-off bins: emptying the bin leaves their items alone."""
    return tuple(source for source in empty_order() if bin_is_enabled(source))


@dataclass(frozen=True)
class SourcedFailure:
    """An item the purge skipped, and which bin it was in."""

    source: str
    failure: BulkFailure


@dataclass
class EmptyBinResult:
    purged_count: int = 0
    failed: list[SourcedFailure] = field(default_factory=list)
    #: Items still in the bins: left for the next call, or failed ones.
    remaining: int = 0


class RecycleBinEmptyService:
    """Each item is its own transaction, so one failing item doesn't stop or undo the others."""

    @classmethod
    def empty(cls, *, org_id: int, actor: str) -> EmptyBinResult:
        """Delete for good the items of every bin of the org, in `empty_order()`, for up to the budget.

        A switched-off bin (`bin_is_enabled`) is neither emptied nor counted. Stops once
        EMPTY_TIME_BUDGET_SECONDS have passed, after at least one item, and reports how
        many remain; calling again goes on from there. Checks no permission:
        the caller has authorized the purge and resolved `org_id` from the active org.
        """
        result = EmptyBinResult()
        resources = bin_resources()
        until = time.monotonic() + EMPTY_TIME_BUDGET_SECONDS
        for source in _served_order():
            done_something = result.purged_count or result.failed
            if done_something and time.monotonic() >= until:
                break
            if source == RecycleBinSource.STORAGE:
                purged = cls._empty_storage(org_id, actor, until)
            else:
                purged = RecycleBinBulkService.purge_many(
                    resources[source], org_id, None, actor=actor, until=until
                )
            result.purged_count += len(purged.purged)
            result.failed.extend(SourcedFailure(source, failure) for failure in purged.failed)
        result.remaining = cls._remaining(org_id, resources)
        return result

    @staticmethod
    def _empty_storage(org_id: int, actor: str, until: float) -> BulkPurgeResult:
        return StorageRecycleBinService(get_storage_manager()).purge_many(
            org_id, None, actor=actor, until=until
        )

    @staticmethod
    def _remaining(org_id: int, resources) -> int:
        """The items still in the org's bins, counted as the bin lists them."""
        return sum(
            StorageRecycleBinService.top_level(org_id).count()
            if source == RecycleBinSource.STORAGE
            else RecycleBinService.binned(resources[source], org_id).count()
            for source in _served_order()
        )
