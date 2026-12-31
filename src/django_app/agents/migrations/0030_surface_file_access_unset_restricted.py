"""Rewrite surface file access rows so that every agent keeps exactly the access it has.

A surface row's flag is allow, deny or unset, and only allow gives the action. For an item,
its own row decides; without one, the nearest folder row above it; several surfaces of an
agent merge per item and action as deny > allow > unset. Rows stored for a rule where an
unset flag took the value of the folders above, any deny above closed the item, and View on
a folder also listed it are rewritten per surface, binned rows included:

1. Each flag of a row takes the strongest value (deny > allow > unset) of the row and every
   folder row above it in the same surface. List is raised on folder rows only.
2. A folder row whose View is deny gets List deny (a View deny closed listing it).
3. A folder row whose View is allow and whose List is not deny gets List allow (View listed it).
4. List on a file row stays as stored; it gives nothing on a file.

A live row is raised by live rows only. A binned row is raised by live rows and by binned
rows of its own bin batch, so a binned folder never opens a live file at its path and a
restore from the recycle bin gives back what the binned rows gave. A row with no path is
left as it is and raises nothing.

It runs after `tables.0346_remove_node_storage_grant_flags`, so the Flow files conversion
reads the rows as they were stored. Backward does nothing: the rewritten rows give what the
stored ones gave under the rule they were stored for.
"""

from collections import defaultdict
from collections.abc import Iterator, Sequence
from itertools import groupby
from typing import NamedTuple
from uuid import UUID

from django.db import migrations

ALLOW, DENY, UNSET = "allow", "deny", "unset"
LIST, VIEW = "can_list", "can_view"
FLAGS = (LIST, VIEW, "can_edit", "can_delete")
_STRENGTH = {DENY: 2, ALLOW: 1}
BATCH_SIZE = 1000

# Each surface row table, with its foreign key to the surface the row belongs to.
SURFACE_ROW_TABLES = (
    ("SurfaceStorageItem", "surface"),
    ("InlineSurfaceStorageItem", "inline_surface"),
    ("AgentInlineSurfaceStorageItem", "agent_inline_surface"),
)


class SurfaceRow(NamedTuple):
    """One row of a surface as the rewrite reads it."""

    pk: int
    # The file's path as rows compare it: a folder always ends with "/". None when unknown.
    path: str | None
    is_live: bool
    bin_batch: UUID | None
    flags: dict[str, str]


def rewritten_flags(rows: Sequence[SurfaceRow]) -> dict[int, dict[str, str]]:
    """The flags of each row of one surface under "only allow gives", by row id (steps 1-4)."""
    folders_by_path: dict[str, list[SurfaceRow]] = defaultdict(list)
    for row in rows:
        if _is_folder(row):
            folders_by_path[row.path].append(row)
    rewritten = {}
    for row in rows:
        sources = [
            folder
            for above in _folders_above(row.path)
            for folder in folders_by_path.get(above, ())
            if folder.is_live or (not row.is_live and folder.bin_batch == row.bin_batch)
        ]
        is_folder = _is_folder(row)
        flags = {
            flag: _strongest(value, [source.flags[flag] for source in sources])
            if is_folder or flag != LIST
            else value
            for flag, value in row.flags.items()
        }
        if is_folder and flags[VIEW] == DENY:
            flags[LIST] = DENY
        elif is_folder and flags[VIEW] == ALLOW and flags[LIST] != DENY:
            flags[LIST] = ALLOW
        rewritten[row.pk] = flags
    return rewritten


def _is_folder(row: SurfaceRow) -> bool:
    return row.path is not None and row.path.endswith("/")


def _folders_above(path: str | None) -> Iterator[str]:
    """Every folder path holding `path`, without `path` itself: "a/b/c" -> "a/", "a/b/"."""
    for index, character in enumerate((path or "")[:-1]):
        if character == "/":
            yield path[: index + 1]


def _strongest(own: str, above: list[str]) -> str:
    """The row's own value, unless a value above is stronger (deny > allow > unset)."""
    strongest = own
    for value in above:
        if _STRENGTH.get(value, 0) > _STRENGTH.get(strongest, 0):
            strongest = value
    return strongest


def _path_key(path: str | None, item_type: str | None) -> str | None:
    if path is not None and item_type == "folder" and not path.endswith("/"):
        return f"{path}/"
    return path


def rewrite_surface_rows(apps, schema_editor) -> None:
    """Apply `rewritten_flags` to each surface of each row table, writing only changed rows."""
    for model_name, surface_field in SURFACE_ROW_TABLES:
        row_model = apps.get_model("agents", model_name)
        rows = (
            row_model._base_manager.order_by(f"{surface_field}_id", "pk")
            .values_list(
                f"{surface_field}_id",
                "pk",
                "active",
                "soft_delete_batch",
                "storage_file__path",
                "storage_file__item_type",
                *FLAGS,
            )
            .iterator(chunk_size=BATCH_SIZE)
        )
        changed = []
        for _, surface_rows in groupby(rows, key=lambda values: values[0]):
            stored = [
                SurfaceRow(
                    pk,
                    _path_key(path, item_type),
                    active,
                    batch,
                    dict(zip(FLAGS, flags, strict=True)),
                )
                for _, pk, active, batch, path, item_type, *flags in surface_rows
            ]
            rewritten = rewritten_flags(stored)
            changed.extend(
                row_model(pk=row.pk, **rewritten[row.pk])
                for row in stored
                if rewritten[row.pk] != row.flags
            )
            if len(changed) >= BATCH_SIZE:
                row_model._base_manager.bulk_update(changed, FLAGS, batch_size=BATCH_SIZE)
                changed = []
        row_model._base_manager.bulk_update(changed, FLAGS, batch_size=BATCH_SIZE)


class Migration(migrations.Migration):
    dependencies = [
        ("agents", "0029_surface_knowledge_to_knowledge_app"),
        ("tables", "0346_remove_node_storage_grant_flags"),
    ]

    operations = [
        migrations.RunPython(rewrite_surface_rows, migrations.RunPython.noop),
    ]
