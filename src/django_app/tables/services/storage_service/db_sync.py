import uuid
from collections.abc import Mapping
from dataclasses import dataclass

from django.db import transaction
from django.db.models import Exists, OuterRef, QuerySet, Value
from django.db.models.constants import OnConflict
from django.db.models.functions import Concat, Substr
from django.utils import timezone
from rbac.authorship import record_last_edits, resolve_author
from rbac.models import Organization
from src.shared.models import UserAction
from tables.models import StorageFile, User
from tables.services.recycle_bin.deleting import record_deleter
from tables.services.storage_service.path_utils import is_trash_path
from tables.signals import rows_bulk_created
from user_audit.recorder import record_user_action, user_audit_hook
from user_audit.targets import TargetDescription, describe


def _name_of(path: str) -> str:
    """Return the last path segment (filename) from an org-relative path."""
    return path.rstrip("/").split("/")[-1]


def _parent_of(path: str) -> str:
    """
    Return the immediate parent directory path, ending in '/', or '' at root.

    Examples:
        "a/b/c.txt" -> "a/b/"
        "c.txt"     -> ""
        "a/b/"      -> "a/"
        "a/"        -> ""
    """
    stripped = path.rstrip("/")
    if "/" not in stripped:
        return ""
    return stripped.rsplit("/", 1)[0] + "/"


def _ancestor_paths(path: str) -> list[str]:
    """
    Return all ancestor folder paths for a given path, ordered from root to parent.

    For "a/b/c.txt" returns ["a/", "a/b/"].
    For "a/b/" returns ["a/"].
    For "a/" or "root.txt" returns [].
    """
    parts = path.rstrip("/").split("/")
    ancestors = []
    for i in range(1, len(parts)):
        ancestors.append("/".join(parts[:i]) + "/")
    return ancestors


def _create_missing_folders(
    org: Organization, folder_paths: list[str], author: User | None
) -> list[StorageFile]:
    """Create the folder rows of `folder_paths` that do not exist yet and return them."""
    created_rows = []
    for folder_path in folder_paths:
        folder_row, created = StorageFile.objects.get_or_create(
            org=org,
            path=folder_path,
            defaults={
                "name": _name_of(folder_path),
                "item_type": "folder",
                "parent_path": _parent_of(folder_path),
                "size": None,
                "s3_modified": None,
                "created_by": author,
            },
        )
        if created:
            created_rows.append(folder_row)
    return created_rows


_BULK_BATCH = 1000


@dataclass(frozen=True)
class SoftDeletedSubtree:
    """What a soft delete binned: one batch, rooted at a file path or a folder path ending in "/"."""

    batch: uuid.UUID
    root_path: str


class StorageFileSync:
    """
    Keeps the StorageFile DB table in sync with storage mutations.
    All path arguments are org-relative (no org_X/ prefix).

    `user` is the acting user (system callers pass none): rows a call creates are authored
    and last edited by it, and an existing row the call edits is only last edited by it;
    its author, or the lack of one, is kept.
    """

    @staticmethod
    def on_upload(
        org_id: int,
        path: str,
        size: int | None = None,
        s3_modified=None,
        *,
        user: object | None = None,
    ) -> None:
        if is_trash_path(path):
            return  # recycle-bin objects are never live files
        org = Organization.objects.get(id=org_id)
        author = resolve_author(user)
        file_row, created = StorageFile.objects.get_or_create(
            org=org,
            path=path,
            defaults={
                "name": _name_of(path),
                "item_type": "file",
                "parent_path": _parent_of(path),
                "size": size,
                "s3_modified": s3_modified,
                "created_by": author,
            },
        )

        if not created:
            update_fields = ["name", "item_type", "parent_path"]
            file_row.name = _name_of(path)
            file_row.item_type = "file"
            file_row.parent_path = _parent_of(path)

            if size is not None:
                file_row.size = size
                update_fields.append("size")

            if s3_modified is not None:
                file_row.s3_modified = s3_modified
                update_fields.append("s3_modified")

            file_row.save(update_fields=update_fields)

        created_folders = _create_missing_folders(org, _ancestor_paths(path), author)
        record_last_edits([file_row, *created_folders], user)

        for ancestor_path in _ancestor_paths(path):
            StorageFile.objects.get_or_create(
                org=org,
                path=ancestor_path,
                defaults={
                    "name": _name_of(ancestor_path),
                    "item_type": "folder",
                    "parent_path": _parent_of(ancestor_path),
                    "size": None,
                    "s3_modified": None,
                },
            )

    @staticmethod
    def on_bulk_upload(
        org_id: int,
        files: list[tuple[str, int]],
        folders=(),
        *,
        user: object | None = None,
        authors_by_path: Mapping[str, int | None] | None = None,
    ) -> None:
        """on_upload for many files [(path, size)] and empty folders at once, in two INSERTs.

        Sends `rows_bulk_created` for exactly the file rows its own INSERT created, the bulk
        counterpart of the `post_save` that `on_upload` fires.

        Args:
            authors_by_path: Author id of each inserted row whose path it names, overriding
                `user`; a cross-org move uses it so moved rows keep their own authors. It
                only applies to rows this call inserts: an existing file or folder keeps
                its author. Paths it does not name (e.g. new ancestor folders) are
                authored by `user`.
        """
        folder_paths = {folder.rstrip("/") + "/" for folder in folders}
        for path in [*(path for path, _ in files), *folder_paths]:
            folder_paths.update(_ancestor_paths(path))

        # `user` authors the rows created here, unless `authors_by_path` names them, and last
        # edits the files and the new folders; folders that already existed are left as they are.
        author = resolve_author(user)
        author_overrides = authors_by_path or {}

        def author_id_of(path: str) -> int | None:
            if path in author_overrides:
                return author_overrides[path]
            return author.pk if author is not None else None

        existing_folder_paths = (
            set(
                StorageFile.objects.filter(org_id=org_id, path__in=folder_paths).values_list(
                    "path", flat=True
                )
            )
            if user is not None
            else set()
        )

        StorageFile.objects.bulk_create(
            [
                StorageFile(
                    org_id=org_id,
                    path=path,
                    name=_name_of(path),
                    item_type="folder",
                    parent_path=_parent_of(path),
                    created_by_id=author_id_of(path),
                )
                for path in sorted(folder_paths)
            ],
            ignore_conflicts=True,
            batch_size=_BULK_BATCH,
        )
        # Update the live rows that exist, insert the rest. An upsert can't do
        # it: the unique (org, path) index only covers live rows, and Django
        # can't name a partial index as the ON CONFLICT target.
        size_by_path = dict(files)
        now = timezone.now()
        existing = list(StorageFile.objects.filter(org_id=org_id, path__in=size_by_path))
        for row in existing:
            row.name = _name_of(row.path)
            row.item_type = "file"
            row.parent_path = _parent_of(row.path)
            row.size = size_by_path[row.path]
            row.updated_at = now
        StorageFile.objects.bulk_update(
            existing,
            ["name", "item_type", "parent_path", "size", "updated_at"],
            batch_size=_BULK_BATCH,
        )
        inserted_ids = _insert_skipping_live_paths(
            [
                StorageFile(
                    org_id=org_id,
                    path=path,
                    name=_name_of(path),
                    item_type="file",
                    parent_path=_parent_of(path),
                    size=size,
                    created_by_id=author_id_of(path),
                )
                # NOTE: never add created_by to an update: an existing file keeps its author.
                # Every path, not only the new ones: a row binned since the read
                # above needs a new live row. Live rows conflict and are skipped.
                for path, size in files
            ]
        )
        if inserted_ids:
            rows_bulk_created.send(
                sender=StorageFile, queryset=StorageFile.objects.filter(pk__in=inserted_ids)
            )
        if user is not None:
            edited_paths = [*(path for path, _ in files), *(folder_paths - existing_folder_paths)]
            record_last_edits(
                StorageFile.objects.filter(org_id=org_id, path__in=edited_paths), user
            )

    @staticmethod
    def on_mkdir(org_id: int, path: str, *, user: object | None = None) -> None:
        """Create the folder row at `path` and any missing ancestors.

        The folder at `path` is recorded as created, not the ancestors it needed. Pass
        `user` None when no person asked for it: nothing is recorded then.
        """
        org = Organization.objects.get(id=org_id)
        author = resolve_author(user)
        folder_path = path.rstrip("/") + "/"

        created_folders = _create_missing_folders(
            org, [folder_path, *_ancestor_paths(folder_path)], author
        )
        record_last_edits(created_folders, user)
        if user is not None:
            for folder in created_folders:
                if folder.path == folder_path:
                    record_user_action(action=UserAction.CREATED, org_id=org_id, target=folder)

    @staticmethod
    def on_soft_delete(org_id: int, path: str, *, user: object | None) -> SoftDeletedSubtree | None:
        """Bin the live file at `path`, or the folder at `path` with everything under it, as one batch.

        Same lookup as on_delete: an exact live file path wins, otherwise `path`
        is a folder. Every row pointing at a binned row (file access
        list rows, session outputs, surface grants) is hard-deleted: a binned file is
        linked to nothing, and a restore brings it back without its links.
        `user` is recorded as who deleted each recycle-bin entry the batch makes,
        and each entry's move to the recycle bin as a user action (not the rows
        binned under a folder). Pass None when no person asked for it: nothing is
        recorded then.
        Returns None when nothing live sits at `path`.
        """
        clean_path = path.rstrip("/")
        live_rows = StorageFile.objects.filter(org_id=org_id)
        if not path.endswith("/") and live_rows.filter(path=clean_path, item_type="file").exists():
            root_path = clean_path
            rows = live_rows.filter(path=clean_path)
        else:
            root_path = clean_path + "/"
            rows = live_rows.filter(path__startswith=root_path)
        if not rows.exists():
            return None

        batch = uuid.uuid4()
        deleted_at = timezone.now()
        binned = rows.update(active=False, soft_deleted_at=deleted_at, soft_delete_batch=batch)
        if not binned:
            # A concurrent delete binned these rows first (the UPDATE waited for
            # its locks, then re-checked active=True). Its objects are its to move.
            return None
        batch_rows = StorageFile.all_objects.filter(soft_delete_batch=batch)
        _delete_links_to(batch_rows)
        bin_entries = _bin_entries_of(batch_rows)
        record_deleter(bin_entries, user, deleted_at=deleted_at)
        if user is not None:
            for entry in bin_entries:
                record_user_action(
                    action=UserAction.MOVED_TO_RECYCLE_BIN, org_id=org_id, target=entry
                )
        return SoftDeletedSubtree(batch=batch, root_path=root_path)

    @staticmethod
    def on_delete(org_id: int, path: str) -> None:
        deleted, _ = StorageFile.objects.filter(org_id=org_id, path=path).delete()

        if deleted == 0:
            prefix = path.rstrip("/") + "/"
            StorageFile.objects.filter(org_id=org_id, path__startswith=prefix).delete()
            StorageFile.objects.filter(org_id=org_id, path=prefix).delete()

    @staticmethod
    def on_move(org_id: int, src: str, dst: str, *, user: object | None = None) -> None:
        """
        Sync a move/rename to `dst`, the ACTUAL backend destination: a file path, or a
        folder base path ending in "/".

        A `src` and `dst` without "/" first try a single-row file update; otherwise (src
        was a folder) every row under `src` gets the `dst` prefix and a recomputed name
        and parent_path. A `src` ending with "/" names the folder only. The moved entry's own row is last edited by `user` and keeps its
        author, or the lack of one; rows beneath a moved folder keep their authors and last
        edits.

        The moved entry is recorded as renamed when only its name changed, else as moved
        (see `record_transfer`); nothing is recorded for a `user` None, or for a folder with
        no row of its own.
        """
        with transaction.atomic():
            updated = 0

            if not dst.endswith("/") and not src.endswith("/"):
                updated = StorageFile.objects.filter(org_id=org_id, path=src).update(
                    path=dst,
                    name=_name_of(dst),
                    parent_path=_parent_of(dst),
                )
                if updated:
                    moved_file = StorageFile.objects.filter(org_id=org_id, path=dst)
                    record_last_edits(moved_file, user)
                    _record_move(org_id, src, dst, user=user)

            if updated == 0:
                src_prefix = src.rstrip("/") + "/"
                dst_prefix = dst.rstrip("/") + "/"

                qs = StorageFile.objects.filter(org_id=org_id, path__startswith=src_prefix)
                qs.update(path=Concat(Value(dst_prefix), Substr("path", len(src_prefix) + 1)))

                moved_rows = list(
                    StorageFile.objects.filter(org_id=org_id, path__startswith=dst_prefix)
                )

                for row in moved_rows:
                    row.parent_path = _parent_of(row.path)
                    row.name = _name_of(row.path)

                StorageFile.objects.bulk_update(moved_rows, ["parent_path", "name"])
                record_last_edits([row for row in moved_rows if row.path == dst_prefix], user)
                _record_move(org_id, src_prefix, dst_prefix, user=user)

    @staticmethod
    @user_audit_hook
    def record_transfer(
        action: UserAction,
        org_id: int,
        entry_path: str | None,
        *,
        source_path: str | None = None,
        user: object | None,
    ) -> None:
        """Record the move, copy or upload that put a storage entry at `entry_path` as a user action.

        Keeps a move's or copy's `source_path` as its previous name. Records nothing for a
        `user` None, or when no live row sits at `entry_path` (a folder with no row of its
        own). Best-effort and free with the switch off (`user_audit_hook`): it runs after
        the object store has committed, so it must never fail the request.
        """
        if user is None or entry_path is None:
            return
        entry = StorageFile.objects.filter(org_id=org_id, path=entry_path).first()
        if entry is None:
            return
        record_user_action(action=action, org_id=org_id, target=entry, previous_name=source_path)

    @staticmethod
    @user_audit_hook
    def describe_entry(org_id: int, path: str) -> TargetDescription | None:
        """Describe the live entry at `path` for a record written once it is gone, or None
        when no row sits there. Best-effort and free with the switch off (`user_audit_hook`)."""
        entry = (
            StorageFile.objects.filter(org_id=org_id, path=path)
            .only("pk", "path", "item_type")
            .first()
        )
        return describe(entry) if entry is not None else None


@user_audit_hook
def _record_move(org_id: int, source_path: str, entry_path: str, *, user: object | None) -> None:
    """Record a move within one org: renamed when the entry kept its folder, else moved."""
    if _parent_of(source_path) != _parent_of(entry_path):
        StorageFileSync.record_transfer(
            UserAction.MOVED, org_id, entry_path, source_path=source_path, user=user
        )
        return
    if user is None:
        return
    entry = (
        StorageFile.objects.filter(org_id=org_id, path=entry_path)
        .only("pk", "path", "item_type")
        .first()
    )
    if entry is not None:
        record_user_action(
            action=UserAction.RENAMED,
            org_id=org_id,
            target=entry,
            previous_name=source_path,
        )


def _insert_skipping_live_paths(rows: list[StorageFile]) -> list[int]:
    """Insert `rows`, skipping each path a live row already holds; return the ids inserted.

    The insert `bulk_create(ignore_conflicts=True)` makes, plus the ids it discards:
    `INSERT ... VALUES ... ON CONFLICT DO NOTHING RETURNING id`, one statement per batch.
    Postgres returns only the rows that statement inserted, so a path a concurrent writer
    took after the caller's read is never counted as inserted here.
    """
    opts = StorageFile._meta
    fields = [
        field for field in opts.concrete_fields if not field.primary_key and not field.generated
    ]
    inserted_ids = []
    # All batches or none, as bulk_create does.
    with transaction.atomic(savepoint=False):
        for start in range(0, len(rows), _BULK_BATCH):
            # bulk_create refuses to return ids with ignore_conflicts, so this calls the
            # insert it is built on.
            returned = StorageFile.objects._insert(
                rows[start : start + _BULK_BATCH],
                fields=fields,
                returning_fields=[opts.pk],
                on_conflict=OnConflict.IGNORE,
            )
            # A one-row batch that conflicts comes back as [None], not [].
            inserted_ids.extend(row[0] for row in returned if row is not None)
    return inserted_ids


def _bin_entries_of(batch_rows: QuerySet) -> list[StorageFile]:
    """The rows of one batch the recycle bin lists: those whose folder wasn't binned with them.

    The same rule as StorageRecycleBinService.top_level. Usually just the deleted
    file or folder; more only when the folder had no row of its own.
    """
    deleted_with_its_folder = batch_rows.filter(path=OuterRef("parent_path"))
    # path and item_type: what describes the entry as a user action (see `describe`).
    return list(batch_rows.exclude(Exists(deleted_with_its_folder)).only("pk", "path", "item_type"))


def _delete_links_to(rows: QuerySet) -> None:
    """Hard-delete every row that points at one of `rows`: a binned file is linked to nothing.

    The base manager reaches binned link rows too, such as a binned surface's
    row. Listed by hand rather than found by reflection, so a new link
    model is a deliberate choice (see test_every_storage_file_link_is_listed).
    """
    for model in storage_file_link_models():
        model._base_manager.filter(storage_file__in=rows).delete()


def storage_file_link_models() -> tuple[type, ...]:
    """Every model with a foreign key to StorageFile."""
    from agents.models import (
        AgentInlineSurfaceStorageItem,
        InlineSurfaceStorageItem,
        SurfaceStorageItem,
    )
    from tables.models import GraphStorageFilePermission, NodeStorageAccessItem, SessionStorageFile

    return (
        SessionStorageFile,
        GraphStorageFilePermission,
        NodeStorageAccessItem,
        SurfaceStorageItem,
        InlineSurfaceStorageItem,
        AgentInlineSurfaceStorageItem,
    )
