"""Bin entries with what a restore of each would bring back: a flow's nodes, an
agent's own surfaces, a surface's tools and sources, a collection's documents.

The machinery only: what each resource shows is its BinPresentation, in presentation.py.
Contents and detail lines name an item when `presentation.may_read` allows it: always
for a type that takes per-item rules, else with READ on the type; the rest are counted
(`hidden_contents`) or say NO_ACCESS.
"""

import operator
import uuid
from collections import defaultdict
from dataclasses import dataclass, field, replace
from functools import reduce
from typing import NamedTuple

from django.db.models import (
    Count,
    Expression,
    F,
    IntegerField,
    Model,
    OuterRef,
    QuerySet,
    Subquery,
    Value,
    Window,
)
from django.db.models.functions import Coalesce, RowNumber
from rbac.access.effective import EffectivePermissions
from rbac.authorship.policy import AUTHOR_FIELD, has_author_field
from tables.services.recycle_bin.authorship import (
    BinEntryAuthorship,
    DeletedWith,
    authorship_details,
)
from tables.services.recycle_bin.bin_service import (
    DEFAULT_ENTRY_ORDERING,
    RecycleBinEntry,
    RecycleBinService,
)
from tables.services.recycle_bin.presentation import (
    BinContent,
    BinDetail,
    BinPresentation,
    ContentCount,
    ContentSource,
    DetailContext,
    HiddenContents,
    may_read,
)
from tables.services.recycle_bin.registry import BinResource

# A row lists at most this many contents; `contents_total` has the full count.
CONTENTS_LIMIT = 100
# "Show all" sends at most this many; a bigger folder or flow says how many more there are.
SHOW_ALL_LIMIT = 5000
# The list's `contents` filter: rows whose restore brings back something, or nothing,
# of the content sources the filter counts (BinPresentation.contents_filter_sources).
CONTENTS_FILTERS: dict[str, dict[str, int]] = {
    "some": {"contents_count__gt": 0},
    "none": {"contents_count": 0},
}


@dataclass(frozen=True)
class RecycleBinEntryWithContents(RecycleBinEntry):
    details: list[BinDetail] = field(default_factory=list)
    contents: list[BinContent] = field(default_factory=list)
    hidden_contents: list[HiddenContents] = field(default_factory=list)
    contents_total: int = 0
    contents_counts: list[ContentCount] = field(default_factory=list)
    # The entry's owner is in the bin too: a restore brings it back without that owner.
    owner_in_bin: bool = False
    # The id of the entry's owner, live or binned; None without an owner field or link.
    owner_id: int | None = None
    missing_custom_libraries: list[str] = field(default_factory=list)


class EntryDetails(NamedTuple):
    """Each entry's detail lines, keyed by entry id, the ids whose owner is in the bin,
    and each entry's owner id (only entries with an owner link are keys)."""

    lines: dict[int, list[BinDetail]]
    owner_in_bin: set[int]
    owner_ids: dict[int, int]


class EntryContents(NamedTuple):
    """What a restore brings back with each entry, keyed by entry id.

    `named` lists what the user may see the names of, `hidden` counts per kind what
    they may not, and `totals` counts everything, both of those included. `counts`
    splits `totals` per kind, one entry a kind, in the order of the content sources.
    """

    named: dict[int, list[BinContent]]
    hidden: dict[int, list[HiddenContents]]
    totals: dict[int, int]
    counts: dict[int, list[ContentCount]]


@dataclass(frozen=True)
class BinRootContents:
    """One binned root's contents for "Show all", shaped like an entry's."""

    contents: list[BinContent]
    hidden_contents: list[HiddenContents]
    contents_total: int


class BinContentsService:
    @classmethod
    def entry_rows(
        cls,
        resource: BinResource,
        presentation: BinPresentation,
        binned: QuerySet,
        *,
        search: str = "",
        ordering: str = DEFAULT_ENTRY_ORDERING,
        contents: str = "",
    ) -> QuerySet:
        """The rows of `binned` filtered and sorted; pass a page of it to to_entries.

        `binned` is RecycleBinService.binned() for `resource`, or the part of it the
        caller may see. `contents` is "some" or "none" to keep only the rows whose
        restore brings back something, or nothing, of the presentation's
        contents_filter_sources; anything else keeps every row. `search` and `ordering`
        are RecycleBinService.entry_rows'.
        """
        if contents in CONTENTS_FILTERS:
            binned = binned.annotate(
                contents_count=cls._contents_count(presentation.contents_filter_sources)
            ).filter(**CONTENTS_FILTERS[contents])
        return RecycleBinService.entry_rows(resource, binned, search=search, ordering=ordering)

    @classmethod
    def to_entries(
        cls,
        resource: BinResource,
        presentation: BinPresentation,
        org_id: int,
        rows,
        *,
        viewer: EffectivePermissions,
        request=None,
    ) -> list[RecycleBinEntryWithContents]:
        """Entries for a page of entry_rows, each with what its restore brings back.

        Args:
            viewer: The request user's permissions in `org_id`. Contents and detail
                lines of a resource type it can't read are counted or hidden, not named.
            request: Makes the avatar URLs of the "Created by" and "Deleted by" lines absolute.
        """
        entries = RecycleBinService.to_entries(rows)
        if resource.names_from is not None and entries:
            names = resource.names_from(
                resource.model.all_objects.filter(pk__in=[entry.id for entry in entries])
            )
            entries = [replace(entry, name=names.get(entry.id, "")) for entry in entries]
        batch_by_parent = {entry.id: entry.batch for entry in entries}
        contents = cls._contents(
            presentation.content_sources,
            batch_by_parent,
            viewer,
            names=presentation.named_contents,
        )
        # Read once per page: the "Comes back" notice is built from the same answer.
        missing_libraries = (
            presentation.missing_custom_libraries(list(batch_by_parent))
            if presentation.missing_custom_libraries is not None and batch_by_parent
            else {}
        )
        details = cls._details(
            resource,
            presentation,
            list(batch_by_parent),
            DetailContext(org_id=org_id, viewer=viewer, missing_custom_libraries=missing_libraries),
            request,
        )
        return [
            RecycleBinEntryWithContents(
                **vars(entry),
                details=details.lines.get(entry.id, []),
                contents=contents.named.get(entry.id, []),
                hidden_contents=contents.hidden.get(entry.id, []),
                contents_total=contents.totals.get(entry.id, 0),
                contents_counts=contents.counts.get(entry.id, []),
                owner_in_bin=entry.id in details.owner_in_bin,
                owner_id=details.owner_ids.get(entry.id),
                missing_custom_libraries=missing_libraries.get(entry.id, []),
            )
            for entry in entries
        ]

    @classmethod
    def contents_of(
        cls, presentation: BinPresentation, root: Model, *, viewer: EffectivePermissions
    ) -> BinRootContents:
        """One binned root's contents, up to SHOW_ALL_LIMIT: the bin's "Show all" for that row.

        A resource whose contents are only counted (a table's keys) lists none. Contents
        of a resource type `viewer` can't read are only counted, as in to_entries.
        """
        contents = cls._contents(
            presentation.content_sources,
            {root.pk: root.soft_delete_batch},
            viewer,
            names=presentation.named_contents,
            limit=SHOW_ALL_LIMIT,
        )
        return BinRootContents(
            contents=contents.named.get(root.pk, []),
            hidden_contents=contents.hidden.get(root.pk, []),
            contents_total=contents.totals.get(root.pk, 0),
        )

    @staticmethod
    def _contents_count(sources: tuple[ContentSource, ...]) -> Expression:
        """Per bin row, in SQL, how many rows of `sources` its restore brings back.

        One correlated count per source, of the rows binned in the entry's own batch.
        0 for a resource with nothing inside.
        """
        counts = [
            Coalesce(
                Subquery(
                    source.model.deleted_objects.filter(
                        **{source.parent_field: OuterRef("pk")},
                        soft_delete_batch=OuterRef("soft_delete_batch"),
                    )
                    .order_by()
                    .values(source.parent_field)
                    .annotate(count=Count("pk"))
                    .values("count"),
                    output_field=IntegerField(),
                ),
                0,
            )
            for source in sources
        ]
        return reduce(operator.add, counts, Value(0, output_field=IntegerField()))

    @staticmethod
    def _contents(
        sources: tuple[ContentSource, ...],
        batch_by_parent: dict[int, uuid.UUID],
        viewer: EffectivePermissions,
        *,
        names: bool = True,
        limit: int | None = CONTENTS_LIMIT,
    ) -> EntryContents:
        """Each entry's named, hidden, total and per-kind contents: at most two queries a source.

        Whatever the number of entries; one query for a source without `names` or a
        hidden one. `limit` caps the names per entry (None for all of them). A source
        whose resource type `viewer` can't read is counted in `hidden`, never named.

        A row counts only if it's binned in its entry's own batch: that's what a
        restore of the entry brings back. One deleted on its own before has
        another batch and stays in the bin.
        """
        contents = EntryContents(
            defaultdict(list), defaultdict(list), defaultdict(int), defaultdict(list)
        )
        if not batch_by_parent:
            return contents
        batches = set(batch_by_parent.values())
        # Sources may share a kind: one count per kind, in the order a source first has it.
        counts_by_kind: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        hidden_by_kind: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
        for source in sources:
            rows = source.model.deleted_objects.filter(
                **{f"{source.parent_field}__in": batch_by_parent.keys()},
                soft_delete_batch__in=batches,
            )
            # One row per (entry, batch): only the entry's own batch is kept.
            counts = {
                parent_id: count
                for parent_id, batch, count in rows.values_list(
                    source.parent_field, "soft_delete_batch"
                ).annotate(count=Count("pk"))
                if batch == batch_by_parent[parent_id]
            }
            for parent_id, count in counts.items():
                contents.totals[parent_id] += count
                counts_by_kind[parent_id][source.kind] += count
            if not names:
                continue
            if not may_read(viewer, source.resource_type):
                for parent_id, count in counts.items():
                    hidden_by_kind[parent_id][source.kind] += count
                continue
            named = rows
            if limit is not None:
                named = rows.annotate(
                    # Per (entry, batch): rows the entry lost in other deletes
                    # must not use up the cap of the batch it would restore.
                    position=Window(
                        RowNumber(),
                        partition_by=[F(source.parent_field), F("soft_delete_batch")],
                        order_by=F("pk").asc(),
                    )
                ).filter(position__lte=limit)
            for parent_id, batch, name in named.order_by("pk").values_list(
                source.parent_field, "soft_delete_batch", source.name_field
            ):
                if batch == batch_by_parent[parent_id]:
                    contents.named[parent_id].append(BinContent(name=name or "", kind=source.kind))
        for parent_id, kind_counts in counts_by_kind.items():
            contents.counts[parent_id].extend(
                ContentCount(kind=kind, count=count) for kind, count in kind_counts.items()
            )
        for parent_id, kind_counts in hidden_by_kind.items():
            contents.hidden[parent_id].extend(
                HiddenContents(kind=kind, count=count) for kind, count in kind_counts.items()
            )
        return contents

    @staticmethod
    def _details(
        resource: BinResource,
        presentation: BinPresentation,
        ids: list[int],
        context: DetailContext,
        request,
    ) -> EntryDetails:
        """Basic info per entry: who created and who deleted it first, then the tab's fields.

        Three queries for the whole list (the fields, the last edits, the users), plus
        a resource's extra lines. Every field of the tab is sent, with a null value when
        it's empty, or NO_ACCESS when it names an item `context.viewer` can't read.

        Only plain descriptive fields: never secrets, URLs with credentials or keys.
        """
        if not ids:
            return EntryDetails({}, set(), {})
        fields = presentation.detail_fields
        paths = {path for detail_field in fields for path in detail_field.paths}
        paths.add("soft_deleted_at")
        author_path = f"{AUTHOR_FIELD}_id" if has_author_field(resource.model) else None
        if author_path is not None:
            paths.add(author_path)
        owner = resource.owner_field
        if owner is not None:
            paths |= {
                f"{owner}__active",
                f"{owner}_id",
                f"{owner}__soft_delete_batch",
                "soft_delete_batch",
            }
        extra = (
            presentation.extra_details(ids, context)
            if presentation.extra_details is not None
            else {}
        )
        rows = list(resource.model.all_objects.filter(pk__in=ids).values("pk", *paths))
        authorship = authorship_details(
            resource.model,
            {
                row["pk"]: BinEntryAuthorship(
                    row[author_path] if author_path else None, row["soft_deleted_at"]
                )
                for row in rows
            },
            request,
            deleted_with=_deleted_with_owner(resource, rows),
        )
        details: dict[int, list[BinDetail]] = {}
        owner_in_bin: set[int] = set()
        owner_ids: dict[int, int] = {}
        for row in rows:
            lines = list(authorship[row["pk"]])
            for detail_field in fields:
                lines.append(
                    BinDetail(
                        label=detail_field.label_of(row),
                        value=detail_field.render(row, context),
                        format=detail_field.format,
                    )
                )
            lines += extra.get(row["pk"], [])
            # False only when there is an owner and it's binned (no owner gives None):
            # RestoreService then brings the row back without its owner, or under the
            # one the resource's restore_without_owner gives it.
            if resource.owner_field is not None and row[f"{resource.owner_field}__active"] is False:
                owner_in_bin.add(row["pk"])
                lines.append(
                    BinDetail(
                        label="Comes back as",
                        value=presentation.binned_owner_notice,
                        format="notice",
                    )
                )
            if owner is not None and row[f"{owner}_id"] is not None:
                owner_ids[row["pk"]] = row[f"{owner}_id"]
            details[row["pk"]] = lines
        return EntryDetails(details, owner_in_bin, owner_ids)


def _deleted_with_owner(resource: BinResource, rows: list[dict]) -> dict[int, DeletedWith]:
    """The entries binned in their owner's batch (a surface deleted with its agent), with that owner."""
    owner = resource.owner_field
    if owner is None:
        return {}
    owner_model = resource.model._meta.get_field(owner).related_model
    return {
        row["pk"]: (owner_model, row[f"{owner}_id"])
        for row in rows
        if row[f"{owner}_id"] is not None
        and row["soft_delete_batch"] is not None
        and row["soft_delete_batch"] == row[f"{owner}__soft_delete_batch"]
    }
