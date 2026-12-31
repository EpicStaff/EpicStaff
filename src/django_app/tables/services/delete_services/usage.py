"""Shared vocabulary for every entity bulk-delete service.

Holds the wire contract — skip reasons, usage report shape, bulk result — in
one place, so each entity service carries only its own referencing-source
knowledge, and the response shape and the 200/207 rule cannot drift apart
between entities.

Nothing here knows about HTTP. `BulkDeleteResult.is_partial` states the domain
fact -- "not everything the caller asked for happened" -- and the view layer
maps that to 207 on a real delete; see BulkDeleteActionMixin.
"""

from collections import defaultdict
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import ClassVar

from django.db import models
from rbac.access.entity_permissions.registry import kinds_of
from rbac.access.entity_permissions.resolver import EntityPermissionResolver
from rbac.models.enums import Permission, ResourceType


class SkipReason(models.TextChoices):
    """Why an existing row was left alone instead of deleted."""

    IN_USE_RESTRICTED = (
        "in_use_restricted",
        "Referenced by resources the caller cannot see",
    )
    PROTECTED = "protected", "Blocked by a database-level delete guard"


@dataclass(frozen=True)
class UsageRef:
    """One referencing entity in a usage sample.

    `resource_type` names the bucket it is counted under. `id` is None for an
    entity the caller cannot view: its name is shown, nothing else about it.
    """

    resource_type: str
    id: int | None
    name: str | None


@dataclass(frozen=True)
class UsageBucket:
    """References to one entity from one resource type.

    Every reference is listed by name; one the caller cannot view carries no id
    and blocks the delete (`has_hidden`), as nothing may be deleted from under an
    item the caller cannot see.

    Attributes:
        total_count: How many references there are; not sent, `visible_count` says it.
        visible_refs: Every reference, named, in id order: the "visible" of the wire
            keys means "shown", hidden items included without their id.
    """

    SAMPLE_LIMIT: ClassVar[int] = 5

    resource_type: str
    total_count: int
    visible_refs: list[UsageRef]

    @property
    def visible_count(self) -> int:
        """How many references are shown: all of them."""
        return len(self.visible_refs)

    @property
    def has_hidden(self) -> bool:
        return any(ref.id is None for ref in self.visible_refs)

    @property
    def truncated(self) -> bool:
        return self.visible_count > self.SAMPLE_LIMIT

    @property
    def visible_sample(self) -> list[UsageRef]:
        return self.visible_refs[: self.SAMPLE_LIMIT]


@dataclass(frozen=True)
class UsageReport:
    """Every bucket for one entity, plus the verdict derived from them.

    An entity with no referencing sources at all (GraphVersion) reports an
    empty bucket list rather than being left out of the response -- the whole
    family shares one shape, so a client needs no per-entity branch.
    """

    buckets: list[UsageBucket] = field(default_factory=list)
    # Flows only: how many of the flow's sessions wait for approval. Not a reference, so it
    # never blocks; None for every other entity, and then left out of the response.
    waiting_sessions: int | None = None

    @property
    def blocked(self) -> bool:
        return any(bucket.has_hidden for bucket in self.buckets)


class BucketCollector:
    """Accumulates deduplicated references for one resource-type bucket.

    Several FK paths routinely reach the same parent -- a Flow reaching a
    config through both a decision-table node and an assistant is *one* flow,
    not two. Collecting through a keyed map makes double-counting structurally
    impossible, instead of leaving each collector to remember a dedup pass.

    `.distinct()` on the underlying queryset does not help: it is per-query, so
    it cannot deduplicate rows that several queries append into one bucket.

    References are keyed on `ref_id`: every id in a bucket points at the same
    parent table, so the id alone is unique.

    Args:
        visible: Returns which of the given referencing ids the caller may view;
            asked once, for every id collected, when the first bucket is built.
    """

    def __init__(
        self, resource_type: str, *, visible: Callable[[set[int]], Collection[int]]
    ) -> None:
        self.resource_type = resource_type
        self._visible = visible
        self._refs: defaultdict[int, dict[int, UsageRef]] = defaultdict(dict)

    @classmethod
    def for_resource(
        cls, resource_type: ResourceType, entity_permissions: EntityPermissionResolver
    ) -> "BucketCollector":
        """A collector of references from the items of `resource_type`, each judged on its own.

        The caller sees a reference in full when they may View its item, by the
        item's own rule or their permissions for new items; any other is named only, and
        blocks the delete. A type without per-item rules (LLM configs) is seen as a whole,
        by the role's View on it. An item in the recycle bin (a source may still reach one)
        is judged as if restored, as the bin judges it. One query, whatever the
        number of references.

        Raises:
            ValueError: `resource_type` has several kinds of item, so a reference's id
                would not say which item it is.
        """
        kinds = kinds_of(resource_type)
        if not kinds:
            may_view = entity_permissions.passes_resource_type_gate(
                resource_type.value, Permission.READ
            )
            return cls(resource_type.value, visible=lambda ref_ids: ref_ids if may_view else set())
        if len(kinds) != 1:
            raise ValueError(f"No single kind of item has the resource type {resource_type}.")
        (kind,) = kinds

        def visible(ref_ids: set[int]) -> set[int]:
            return entity_permissions._viewable_ids(kind, ref_ids, include_binned=True)

        return cls(resource_type.value, visible=visible)

    def add(self, entity_id: int, ref_id: int, ref_name: str | None) -> None:
        """Record one reference, ignoring it if this parent is already known."""
        self._refs[entity_id].setdefault(
            ref_id,
            UsageRef(
                resource_type=self.resource_type,
                id=ref_id,
                name=ref_name,
            ),
        )

    def add_rows(self, rows: Iterable[tuple[int, int, str | None]]) -> None:
        """Record `(entity_id, ref_id, ref_name)` triples."""
        for entity_id, ref_id, ref_name in rows:
            self.add(entity_id, ref_id, ref_name)

    def bucket_for(self, entity_id: int) -> UsageBucket:
        # Sorted because the source queries have no ORDER BY: without it the
        # capped sample could differ between a preview and a refresh.
        refs = sorted(self._refs.get(entity_id, {}).values(), key=lambda ref: ref.id)
        return UsageBucket(
            resource_type=self.resource_type,
            total_count=len(refs),
            visible_refs=[
                ref if ref.id in self._visible_ref_ids else replace(ref, id=None) for ref in refs
            ],
        )

    @cached_property
    def _visible_ref_ids(self) -> set[int]:
        collected = {ref_id for refs in self._refs.values() for ref_id in refs}
        return set(self._visible(collected)) if collected else set()


def build_reports(
    ids: Iterable[int], collectors: Iterable[BucketCollector]
) -> dict[int, UsageReport]:
    """One report per id, with every collector contributing a bucket.

    Every id gets an entry, including ids whose buckets are all empty, so the
    response shape does not vary between rows or between entities.
    """
    collectors = list(collectors)
    return {
        entity_id: UsageReport(
            buckets=[collector.bucket_for(entity_id) for collector in collectors]
        )
        for entity_id in ids
    }


@dataclass(frozen=True)
class SkipEntry:
    """One id that exists and was deliberately not deleted."""

    id: int
    reason: SkipReason


@dataclass(frozen=True)
class BulkDeleteResult:
    """The outcome of one bulk-delete call, for every entity.

    `deletable_ids` is populated in both modes -- it answers "what would go".
    `deleted_ids` answers "what actually went", and is empty on a dry run, so a
    preview can never be misread as a deletion.
    """

    dry_run: bool
    deletable_ids: list[int]
    deleted_ids: list[int]
    not_found_ids: list[int]
    skipped: list[SkipEntry]
    usage: dict[int, UsageReport]

    @property
    def deleted_count(self) -> int:
        return len(self.deleted_ids)

    @property
    def is_partial(self) -> bool:
        """True when some requested id was not found or was left alone.

        The single definition of the rule for every entity. The view layer
        turns this into 207 Multi-Status on a real delete.
        """
        return bool(self.not_found_ids or self.skipped)
