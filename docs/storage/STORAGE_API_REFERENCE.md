# Storage API Reference

## Complete API Endpoint Documentation

This document provides a comprehensive reference for all storage-related API endpoints with request/response examples.

Base path: `/api/storage/`

---

## Authentication & organization scoping

All storage endpoints require authentication and the `X-Organization-Id` header
identifying the **active organization** (see `rbac/roles_and_permissions.md` and
`rbac/organization_scoping.md`). Files are stored and served **per organization** —
every operation acts only on the active org's files (internally keyed by
`org_{id}/…`; the path never contains a user identifier).

Access is gated by the caller's **FILES** permission in the active org:

| Permission | Endpoints |
|---|---|
| `READ` | list, tree, search, info, preview, files, usage, graph-files, upload-limits, add-to-graph, remove-from-graph, recycle-bin, recycle-bin/{id}/contents |
| `EXPORT` | download, download-zip |
| `CREATE` | upload (replacing an existing file also needs `UPDATE`), mkdir, recycle-bin/restore |
| `UPDATE` | rename, move, copy |
| `DELETE` | delete |

Linking files to a flow edits the flow, so `add-to-graph` and `remove-from-graph` also need
**FLOWS** `UPDATE`, and `graph-files` also needs **FLOWS** `READ`.

`recycle-bin/purge` deletes for good, so only a superadmin may call it, and only from a
signed-in session: every API key gets `403`.

A caller lacking the required permission gets `403`. Built-in role grants:
Org Admin = C R U D E; Member = C R U E; Viewer = R.

**Cross-org file transfer** — `move` / `copy` with
`source_org_id != destination_org_id` — is **superadmin-only**, and only from a
signed-in session; any other caller, and every API key, gets `403`. Such a request must still send the `X-Organization-Id` header (any org
the caller can resolve); the active org is otherwise unused for the transfer.

**Graph references are org-scoped.** `add-to-graph` links files only to graphs in the
active org, and `graph-files` serves only an active-org graph — a graph id from
another org (or a non-existent one) is rejected exactly like a missing id, with no
existence leak.

---

## Table of Contents

1. [List Files](#list-files)
2. [Folder Tree](#folder-tree)
3. [Search Files](#search-files)
4. [File Info](#file-info)
5. [Download File](#download-file)
6. [Preview File](#preview-file)
7. [Upload Limits](#upload-limits)
8. [Upload a File](#upload-a-file)
9. [Download ZIP](#download-zip)
10. [Create Folder](#create-folder)
11. [Bulk Delete](#bulk-delete)
12. [Usage](#usage)
13. [Rename](#rename)
14. [Move](#move)
15. [Copy](#copy)
16. [Add to Graph](#add-to-graph)
17. [Remove from Graph](#remove-from-graph)
18. [Graph Files](#graph-files)
19. [Session Output Files](#session-output-files)
20. [Files by ID](#files-by-id)
21. [Recycle Bin](#recycle-bin)
22. [Blocked Extensions Reference](#blocked-extensions-reference)
23. [Archive Format Reference](#archive-format-reference)
24. [Path Normalization](#path-normalization)
25. [HTTP Status Codes](#http-status-codes)

The entries returned by list, tree, search and info also carry `id`, `created_by`, `created_at`,
`last_edited_by` and `last_edited_at`. The examples below leave them out.

---

## List Files

**GET** `/api/storage/list/`

Lists files and folders at the given path.

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `path` | string | No | `""` | Directory path to list |

**Response:** `200 OK`
```json
{
    "path": "reports",
    "items": [
        {"name": "Q1-summary.pdf", "type": "file", "size": 102400, "modified": "2026-04-15T10:30:00Z", "is_empty": false},
        {"name": "charts", "type": "folder", "size": 0, "modified": null, "is_empty": true}
    ]
}
```

**Error:** `404 Not Found`
```json
{"type": "client_error", "errors": [{"code": "not_found", "detail": "Path does not exist: nonexistent/folder", "attr": "path", "context": null}]}
```

**Item fields:**

| Field | Type | Description |
|-------|------|-------------|
| `name` | string | File or folder name |
| `type` | string | `"file"` or `"folder"` |
| `size` | integer | Size in bytes; `0` for folders |
| `modified` | string \| null | ISO 8601 timestamp; `null` when unknown |
| `is_empty` | boolean | Always present. `true` if the folder has no children; always `false` for files |

---

## Folder Tree

**GET** `/api/storage/tree/`

Returns the entire folder subtree under `path` as a nested structure. The whole response is read from the `StorageFile` mirror in the database, not from S3 — much faster than N calls to `/list/`. Files only appear as leaf nodes with `children: null`; folders carry a `children` array (possibly empty).

**Query Parameters:**

| Parameter | Type | Required | Default | Description |
|-----------|------|----------|---------|-------------|
| `path` | string | No | `""` | Root path for the subtree. Empty = org root. |
| `max_depth` | integer | No | unlimited | Max levels to return, counted **from** `path` (not from the org root). Must be ≥ 1. |

**Response:** `200 OK`
```json
{
    "path": "reports",
    "truncated": false,
    "tree": {
        "name": "reports",
        "path": "reports/",
        "type": "folder",
        "size": 0,
        "modified": null,
        "children": [
            {
                "name": "2025",
                "path": "reports/2025/",
                "type": "folder",
                "size": 0,
                "modified": null,
                "children": [
                    {
                        "name": "q1.pdf",
                        "path": "reports/2025/q1.pdf",
                        "type": "file",
                        "size": 102400,
                        "modified": "2026-04-15T10:30:00Z",
                        "children": null
                    }
                ]
            },
            {
                "name": "empty_folder",
                "path": "reports/empty_folder/",
                "type": "folder",
                "size": 0,
                "modified": null,
                "children": []
            }
        ]
    }
}
```

**Field notes:**

| Field | Description |
|-------|-------------|
| `path` (top-level) | The requested path, unchanged |
| `truncated` | `true` if the hard cap of **50 000 entries** was hit |
| `tree.children` | `null` for files, array (possibly empty) for folders |
| Folder paths | Always end with `/` |
| File paths | Never end with `/` |

**`max_depth` behavior:** depth is measured from the queried path. With `?path=a/b&max_depth=2`, you see up to `a/b/X/Y`. Content deeper than `max_depth` is collapsed into synthetic empty folders at the cut — ancestors within range are always shown, even if their only content is below the cut.

**Errors:**
- `404 Not Found` — `path` does not exist
- `400 Bad Request` — `path` points to a file rather than a folder

---

## Search Files

**GET** `/api/storage/search/`

Substring match on filename (the last path segment). Backed by a Postgres `pg_trgm` GIN index on the `StorageFile` mirror, not live S3 — normal writes stay in sync via `StorageFileSync`, but if you bypass the API to mutate the backend you'll need to run `backfill_storage_files` / `prune_storage_files`.

**Query Parameters:**

| Parameter | Type | Required | Default | Constraints | Description |
|-----------|------|----------|---------|-------------|-------------|
| `q` | string | Yes | — | min 2, max 100 chars | Substring to match, case-insensitive |
| `path` | string | No | `""` | — | Restrict results to this subtree |
| `limit` | integer | No | `50` | 1–200 | Max results to return |
| `offset` | integer | No | `0` | ≥ 0 | Pagination offset |

**Response:** `200 OK`
```json
{
    "total": 137,
    "offset": 0,
    "limit": 50,
    "results": [
        {"path": "reports/2025/q1_report.pdf", "name": "q1_report.pdf"},
        {"path": "archive/old_report.txt",    "name": "old_report.txt"}
    ]
}
```

**Field notes:**

| Field | Description |
|-------|-------------|
| `total` | Total matching rows across all pages |
| `results[].path` | Full org-relative path |
| `results[].name` | Last path segment (the matched filename) |

Response is intentionally lean — no `size`/`modified`. Call `/api/storage/info/?path=...` for full metadata on a click.

**Semantics:**
- **Files only.** Folders are not returned.
- **Filename only.** Search for `report` matches `q1_report.pdf` but not the folder `reports/`.
- **Case-insensitive.** `REPORT` and `report` return the same results.
- **Substring, not fuzzy.** `reprot` returns nothing — typo tolerance is out of scope.
- **Missing `path`** returns an empty result set, not 404.

**Errors:**
- `400 Bad Request` — `q` shorter than 2 chars, or other validation failure

---

## File Info

**GET** `/api/storage/info/`

Returns metadata for a file or folder, including linked graphs. `graphs` is empty when the
caller lacks **FLOWS** `READ`.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `path` | string | Yes | Path to the file or folder |

**Response (file):** `200 OK`
```json
{
    "name": "Q1-summary.pdf",
    "path": "reports/Q1-summary.pdf",
    "size": 102400,
    "content_type": "application/pdf",
    "modified": "2026-04-15T10:30:00Z",
    "graphs": [{"id": 1, "name": "Monthly Report Flow"}]
}
```

**Response (folder):** `200 OK`
```json
{
    "name": "reports",
    "path": "reports/",
    "modified": "2026-04-15T10:30:00Z",
    "graphs": []
}
```

**Error:** `404 Not Found`
```json
{"type": "client_error", "errors": [{"code": "not_found", "detail": "File does not exist: some/path", "attr": "path", "context": null}]}
```

---

## Download File

**GET** `/api/storage/download/`

Downloads a single file as a binary stream. Requires `files:export`; to view a file's content with `files:read` only, use [Preview File](#preview-file).

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `path` | string | Yes | Path to the file |

**Request Headers (optional):** `Range: bytes=<first>-[<last>]` returns only that part.

**Response:** `200 OK` (whole file) or `206 Partial Content` (with `Range`)
- Content-Type: `application/octet-stream`
- Header: `Content-Disposition: attachment; filename="<name>"`, or `filename*=utf-8''<percent-encoded name>` when the name is not ASCII
- Header: `Content-Length` (the body is streamed, never held whole by the server)
- Header: `Content-Range` (206 only)
- Body: Binary file stream

**Error:** `416 Range Not Satisfiable` (`range_not_satisfiable`) — the range starts past the end of the file.

**Error:** `404 Not Found`
```json
{"type": "client_error", "errors": [{"code": "not_found", "detail": "File does not exist: some/path", "attr": "path", "context": null}]}
```

---

## Preview File

**GET** `/api/storage/preview/`

Returns a single file's content for in-app viewing. Requires `files:read`. Same content as [Download File](#download-file), served inline.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `path` | string | Yes | Path to the file |

**Request Headers (optional):** `Range: bytes=<first>-[<last>]` returns only that part.

**Response:** `200 OK` (whole file) or `206 Partial Content` (with `Range`)
- Content-Type: `application/octet-stream`
- Header: `Content-Disposition: inline; filename="<name>"`, or `filename*=utf-8''<percent-encoded name>` when the name is not ASCII
- Header: `Content-Length` (the body is streamed)
- Header: `Content-Range` (206 only)
- Body: Binary file stream

**Error:** `416 Range Not Satisfiable` (`range_not_satisfiable`) — the range starts past the end of the file.

**Error:** `404 Not Found`
```json
{"type": "client_error", "errors": [{"code": "not_found", "detail": "File does not exist: some/path", "attr": "path", "context": null}]}
```

---

## Upload Limits

**GET** `/api/storage/upload-limits/`

The limits [Upload a File](#upload-a-file) enforces for the active organization, so a
client can reject a file before sending it. Needs `FILES:READ`.

**Response:** `200 OK`
```json
{
    "max_file_size": 2147483648,
    "max_knowledge_file_size": 52428800,
    "max_archive_size": 52428800,
    "free_bytes": 53687091200,
    "archive_suffixes": [".tar", ".tar.bz2", ".tar.gz", ".tar.xz", ".taz", ".tbz", ".tbz2", ".tgz", ".txz", ".zip"],
    "document_extensions": [".apk", ".docm", ".docx", ".dotx", ".epub", ".jar", ".odf", ".odg", ".odp", ".ods", ".odt", ".otp", ".ots", ".ott", ".potx", ".ppsx", ".pptm", ".pptx", ".war", ".xlsm", ".xlsx", ".xltx", ".xpi"]
}
```

| Field | Type | Description |
|-------|------|-------------|
| `max_file_size` | integer \| null | Max bytes of one plain file (`DJANGO_MAX_STREAM_UPLOAD_FILE_SIZE`); `null` = unlimited |
| `max_knowledge_file_size` | integer \| null | Max bytes of one knowledge document (`DJANGO_MAX_UPLOAD_FILE_SIZE`); `null` = unlimited |
| `max_archive_size` | integer | Max compressed bytes of one archive (`DJANGO_MAX_ARCHIVE_FILE_SIZE`); never `null` |
| `free_bytes` | integer | Bytes the organization may still upload (quota minus used, never below 0) |
| `archive_suffixes` | string[] | Lower-case suffixes, with the leading dot, of names uploaded as archives; sorted |
| `document_extensions` | string[] | Lower-case extensions, with the leading dot, never unpacked even if they match an archive suffix; sorted |

A file name is uploaded as an archive — and capped by `max_archive_size` instead
of `max_file_size` — iff its lower-cased name ends with one of `archive_suffixes`
and with none of `document_extensions`. This is exactly the server's routing rule.

`free_bytes` is a snapshot: it ignores uploads still in flight and does not credit
a file an upload would overwrite (the upload itself only charges the size
difference). It shrinks as files are added, so read it again before each batch;
the upload's own `413` stays authoritative. Files in the recycle bin count as used,
so an upload bigger than `free_bytes` can still succeed when it may purge the bin
(see [Upload a File](#upload-a-file)).

**Errors:** `400` no `X-Organization-Id` header (`org_context_required`) · `401` not
authenticated · `403` missing `FILES:READ`, or the header names an organization the
caller is not a member of.

---

## Upload a File

**POST** `/api/storage/upload/stream`

Streams one file into storage. The request body is the raw file — Django reads it
in chunks and pipes it into object storage, so memory stays bounded by one part
regardless of file size. One plain file may be at most
`DJANGO_MAX_STREAM_UPLOAD_FILE_SIZE` (default `2gb`; `none` = unlimited) and one
archive at most `DJANGO_MAX_ARCHIVE_FILE_SIZE` (default `50mb`, compressed); a
bigger one is rejected with `413` (`upload_too_large`). Everything is also bounded
by the organization's free storage quota (`413`, `storage_quota_exceeded`).
When the file does not fit and the caller is signed in with a session and has
`FILES:DELETE`, the organization's oldest recycle bin entries are purged first, only
as many as needed; `recycle_bin_purged` in the response lists them. Copy and
cross-org move do the same.
Read the limits up front from [Upload Limits](#upload-limits).

When the request declares a `Content-Length` over the size limit, it is rejected
with `413` at once, before it waits for an upload slot (so never with a `429` or
`503` a client would retry). The quota is checked once the upload holds a slot,
before any of the body is read. Both limits are enforced again on the bytes
actually received, so a missing or wrong `Content-Length` is still stopped.

An archive (`.zip`, `.tar`, `.tgz`, `.taz`, `.tar.gz`, `.tar.bz2`, `.tbz`, `.tbz2`,
`.tar.xz`, `.txz`) up to `DJANGO_MAX_ARCHIVE_FILE_SIZE` is unpacked into a new
folder instead of being stored. A file that carries an archive extension without
actually being one is stored as a plain file. Document formats (`.xlsx`, `.docx`,
`.pptx`, `.jar`, etc.) are stored as-is and never extracted.

Note the exact path: there is **no trailing slash**.

**Request:**
- Content-Type: `application/octet-stream`
- Body: the raw file bytes (not `multipart/form-data`, one file per request)

| Query param | Type | Required | Description |
|-------------|------|----------|-------------|
| `path` | string | No | Destination directory; omit for the storage root |
| `filename` | string | Yes | Target file name; must not contain a path separator |

**Validation rules:**
- Blocks executable extensions (see [Blocked Extensions Reference](#blocked-extensions-reference))
- Blocks unsupported archive formats (see [Archive Format Reference](#archive-format-reference))
- Rejects names with control characters or blank segments (file name and `path`)
- Rejects a name segment over 255 bytes (UTF-8) and a path over 1000 characters
  or whose storage key would exceed 1024 bytes — also for archive members and the
  folder an archive unpacks into (`400`)
- Rejects a `path` whose folder, or one of its parents, is an existing file
  (`409 storage_path_is_file`)
- Replacing an existing file needs `FILES:UPDATE` besides `FILES:CREATE`
  (`403 overwrite_not_permitted`); an archive always unpacks into a new folder
  and replaces nothing
- Checks the whole archive before anything is written: executables inside,
  empty, password-protected or damaged archives, zip-slip and symlinked members,
  tar members that are not plain files or folders (hardlinks, FIFOs, devices,
  sparse files), tar headers over 64 KiB, ZIP members compressed with
  any method other than Stored and Deflate (e.g. bzip2, LZMA, Deflate64), bad member names, a file and a folder
  with the same name, more than `DJANGO_MAX_ARCHIVE_ENTRIES` entries; empty
  folders inside are kept. Each of these answers `400`
- The unpacked size has no cap of its own: an archive that would not fit the
  organization's free storage quota is rejected with `413`

**Response (regular file):** `200 OK`
```json
{"status": "DONE", "path": "reports/data.csv", "size": 5120, "recycle_bin_purged": []}
```

**Response (archive):** `200 OK`
```json
{
    "status": "DONE",
    "path": "reports/dataset",
    "extracted": ["reports/dataset/file1.csv", "reports/dataset/file2.csv"],
    "recycle_bin_purged": []
}
```

The folder is named after the archive; when the name is taken it becomes `dataset (1)`, `dataset (2)`, ….
Each `recycle_bin_purged` item is `{"name", "size"}`; `name` is `null` when the caller lacks `FILES:READ`.

**Errors:** `400` blocked extension, malformed or too long name/path, or bad
archive · `401` not authenticated (with `WWW-Authenticate`) · `403` missing
`FILES:CREATE` in the active organization (`permission_denied`), or replacing an
existing file without `FILES:UPDATE` (`overwrite_not_permitted`) · `408` no body data for `DJANGO_UPLOAD_IDLE_TIMEOUT`
(`upload_idle_timeout`) or the upload ran past `DJANGO_UPLOAD_MAX_DURATION`
(`upload_duration_exceeded`) · `413` over `DJANGO_MAX_STREAM_UPLOAD_FILE_SIZE` or
`DJANGO_MAX_ARCHIVE_FILE_SIZE` (`upload_too_large`) or over the organization
storage quota (`storage_quota_exceeded`) · `429` + `Retry-After` the organization already runs
`DJANGO_UPLOAD_MAX_CONCURRENCY_PER_ORG` uploads on this worker
(`org_upload_limit_reached`) · `409` the target folder or one of its parents is a
file (`storage_path_is_file`) · `500` unexpected server error · `503` +
`Retry-After` no upload slot freed up within `DJANGO_UPLOAD_SLOT_TIMEOUT`
(`upload_slots_busy`) · `503` + `Retry-After: 30` object storage unreachable, or no
folder name for an archive could be claimed in it (`storage_unavailable`).
An aborted upload leaves no object and no row behind.

```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "'setup.exe' has a blocked executable extension", "attr": null, "context": null}]}
```

---

## Download ZIP

**POST** `/api/storage/download-zip/`

Packages one or more files and/or folders into a ZIP archive and streams it. Folders are recursively included.

**Request:**
```json
{"paths": ["reports/file1.csv", "reports/file2.csv"]}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `paths` | string[] | Yes | Paths to include in the ZIP (at most 1000) |

**Response:** `200 OK`
- Content-Type: `application/zip`
- Header: `Content-Disposition: attachment; filename="<name>.zip"` for one file or folder, `download.zip` for several paths
- Body: Binary ZIP stream

A file selected more than once (a repeated path, or inside another selected folder) is included once. The archive is built while streaming, so it is never held in memory whole.

**Error:** `400 Bad Request` when `paths` is empty or has more than 1000 entries, a path does not exist, or the selection holds more files than `DJANGO_MAX_ARCHIVE_ENTRIES`.
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "...", "attr": "paths", "context": null}]}
```

---

## Create Folder

**POST** `/api/storage/mkdir/`

Creates a new folder at the specified path, including any intermediate directories.

**Request:**
```json
{"path": "reports/2026"}
```

**Response:** `201 Created`
```json
{"path": "reports/2026", "created": true}
```

**Error:** `409 Conflict`
```json
{"type": "client_error", "errors": [{"code": "storage_path_exists", "detail": "Path already exists: reports/2026", "attr": null, "context": null}]}
```

---

## Bulk Delete

**DELETE** `/api/storage/delete/`

Moves one or more files or folders to the [recycle bin](#recycle-bin). Folders are moved with everything inside.

**Request:**
```json
{"paths": ["reports/old-file.csv", "reports/archive"]}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `paths` | string[] | Yes | At least 1 path required; the storage root is refused, a path with nothing at it is skipped |

**Response:** `204 No Content`

Deleting permanently removes the links pointing at the deleted files (flow attachments,
session outputs, surface grants); restoring from the recycle bin does not bring them back.
Call [Usage](#usage) first to warn about them.

---

## Usage

**POST** `/api/storage/usage/`

Read-only check to call before a delete: reports the flows, surfaces and agents that would lose
their link to the given paths. Same lookup as the delete — a path naming a live file means that
file, any other path means the folder and everything under it. A path with nothing at it
contributes nothing.

**Request:**
```json
{"paths": ["reports/data.csv", "reports/archive"]}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `paths` | string[] | Yes | 1 to 500 paths |

**Response:** `200 OK`
```json
{
    "flows": {"used": true, "items": [{"id": 1, "name": "Monthly Report Flow"}]},
    "surfaces": {"used": true, "items": []},
    "agents": {"used": false, "items": []}
}
```

Flows are those the files are attached to, plus those with a node whose inline surface is
linked to them; agents are those running such a node. `used` is true whenever a link exists,
whatever the caller may read. `items` lists the entries (by name, then id) only when the caller
holds `READ` on that resource type (flows, surfaces, agents); otherwise it is empty.

---

## Rename

**POST** `/api/storage/rename/`

Renames a file or folder in-place. Cannot rename to a blocked executable extension.

**Request:**
```json
{"from_path": "reports/old-name.pdf", "to_path": "reports/new-name.pdf"}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `from_path` | string | Yes | Current path of the file or folder |
| `to_path` | string | Yes | New full path |

**Response:** `200 OK`
```json
{"from": "reports/old-name.pdf", "to": "reports/new-name.pdf", "success": true}
```

**Error (source not found):** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Source path does not exist: ...", "attr": "from", "context": null}]}
```

**Error (destination exists):** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Destination already exists: ...", "attr": "to", "context": null}]}
```

**Error (blocked extension):** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "...", "attr": "to_path", "context": null}]}
```

---

## Move

**POST** `/api/storage/move/`

Moves a file or folder into another folder. Supports cross-organization moves by providing `source_org_id` and `destination_org_id`. If the destination folder already has an entry with that name, the name is auto-incremented, as in [Copy](#copy).

> **Note:** Cross-org move is non-atomic. If the delete step fails after the copy completes, the file will exist in both organizations.

A cross-org move counts against the destination organization's storage quota. When it does not fit, even after purging the recycle bin (see [Upload a File](#upload-a-file)), it fails with `413` and the source is left untouched.

**Request (same org):**
```json
{"from_path": "reports/file.pdf", "to_path": "archive"}
```

**Request (cross-org):**
```json
{
    "from_path": "reports/file.pdf",
    "to_path": "archive",
    "source_org_id": 1,
    "destination_org_id": 2
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `from_path` | string | Yes | Source path |
| `to_path` | string | Yes | Destination folder; the entry keeps its own name there. `"/"` = storage root (an empty string is refused) |
| `source_org_id` | integer \| null | No | Source organization ID for cross-org move. Send both org ids or neither; they must differ |
| `destination_org_id` | integer \| null | No | Destination organization ID for cross-org move |

**Response:** `200 OK`
```json
{"from": "reports/file.pdf", "to": "archive", "success": true, "recycle_bin_purged": []}
```

**Error:** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Source path does not exist: ...", "attr": "from", "context": null}]}
```

**Error (into itself):** `400 Bad Request` — the destination is the source or one of its subfolders.
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Cannot move an entry into itself or one of its subfolders.", "attr": null, "context": null}]}
```

**Error:** `413` — a cross-org move that does not fit the destination organization's storage quota.

---

## Copy

**POST** `/api/storage/copy/`

Copies a file or folder into a folder. Supports cross-organization copies. If the destination folder already has an entry with that name, the name is auto-incremented: `file.pdf` → `file (1).pdf` → `file (2).pdf`.

**Request (same org):**
```json
{"from_path": "reports/file.pdf", "to_path": "backup"}
```

**Request (cross-org):**
```json
{
    "from_path": "reports/file.pdf",
    "to_path": "backup",
    "source_org_id": 1,
    "destination_org_id": 2
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `from_path` | string | Yes | Source path |
| `to_path` | string | Yes | Destination folder; the entry keeps its own name there. `"/"` = storage root (an empty string is refused) |
| `source_org_id` | integer \| null | No | Source organization ID for cross-org copy. Send both org ids or neither; they must differ |
| `destination_org_id` | integer \| null | No | Destination organization ID for cross-org copy |

**Response:** `200 OK`
```json
{"from": "reports/file.pdf", "to": "backup", "success": true, "recycle_bin_purged": []}
```

**Error:** `413` — the copy (every file in a copied folder included) does not fit the destination organization's storage quota. Nothing is left behind.

---

## Add to Graph

**POST** `/api/storage/add-to-graph/`

Links one or more existing storage paths to one or more graphs. Creates `StorageFile` records as needed.

**Request:**
```json
{"paths": ["reports/data.csv", "images/logo.png"], "graph_ids": [1, 2]}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `paths` | string[] | Yes | Paths to the files or folders |
| `graph_ids` | integer[] | Yes | Graph IDs to link |

**Response:** `201 Created`
```json
[
    {"id": 10, "graph_id": 1, "path": "reports/data.csv", "added_at": "2026-04-15T10:30:00Z"},
    {"id": 11, "graph_id": 2, "path": "reports/data.csv", "added_at": "2026-04-15T10:30:00Z"},
    {"id": 12, "graph_id": 1, "path": "images/logo.png", "added_at": "2026-04-15T10:30:00Z"},
    {"id": 13, "graph_id": 2, "path": "images/logo.png", "added_at": "2026-04-15T10:30:00Z"}
]
```

**Error:** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Path does not exist: bad/path.txt", "attr": "paths", "context": null}]}
```

**Error (graph not in the active org, or non-existent):** `400 Bad Request`
```json
{"type": "client_error", "errors": [{"code": "invalid", "detail": "Graphs not found: [999, 1000]", "attr": "graph_ids", "context": null}]}
```

Only graphs in the caller's **active organization** may be linked. A cross-org id
and a non-existent id are reported identically (no existence leak), and the whole
request is rejected atomically — nothing is linked unless every id is valid.

---

## Remove from Graph

**DELETE** `/api/storage/remove-from-graph/`

Unlinks one or more storage paths from one or more graphs.

**Request:**
```json
{"paths": ["reports/data.csv"], "graph_ids": [1]}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| `paths` | string[] | Yes | Paths to the files or folders |
| `graph_ids` | integer[] | Yes | Graph IDs to unlink |

**Response:** `204 No Content`

---

## Graph Files

**GET** `/api/storage/graph-files/`

Lists all storage paths linked to a specific graph.

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `graph_id` | integer | Yes | Graph ID to query |

**Response:** `200 OK`
```json
[
    {"id": 10, "graph_id": 1, "path": "reports/data.csv", "added_at": "2026-04-15T10:30:00Z"},
    {"id": 11, "graph_id": 1, "path": "reports/charts/", "added_at": "2026-04-15T10:31:00Z"}
]
```

**Error:** `403 Forbidden` — the caller lacks **FLOWS** `READ` (checked before the graph is
looked up, for any `graph_id`).

**Error:** `404 Not Found`
```json
{"type": "client_error", "errors": [{"code": "not_found", "detail": "Graph not found: 999", "attr": "graph_id", "context": null}]}
```

---

## Session Output Files

**GET** `/api/sessions/{id}/output-files/`

Lists all files written to storage during a session's execution. This endpoint lives on the `SessionViewSet`, not on `StorageAPIView`.

**Path Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `id` | integer | Session ID |

**Response:** `200 OK`
```json
[
    {"id": 5, "path": "reports/generated-report.pdf", "name": "generated-report.pdf", "added_at": "2026-04-15T11:00:00Z"}
]
```

---

## Files by ID

**GET** `/api/storage/files/?ids=1,2`

Returns the files and folders with these ids in the active org. An id that is missing, in the
recycle bin or in another org is left out.

**Response:** `200 OK` — a list of entries with `id`, `path`, `name`, `item_type` (`"file"` or
`"folder"`), `size`, `s3_modified`, `is_system`, `parent_path`, `created_by`, `created_at`,
`updated_at`, `last_edited_by` and `last_edited_at`.

---

## Recycle Bin

| Endpoint | What it does |
|----------|--------------|
| **GET** `/api/storage/recycle-bin/` | Lists the deleted entries. Query: `limit` (default 50, max 100), `offset`, `search`, `item_type` (`file` or `folder`), `ordering` (default `-deleted_at`) |
| **GET** `/api/storage/recycle-bin/{id}/contents/` | Lists what a deleted folder holds, up to 5000 items |
| **POST** `/api/storage/recycle-bin/restore/` | Restores entries. The links they had to flows, surfaces and sessions do not come back |
| **POST** `/api/storage/recycle-bin/purge/` | Deletes entries for good. Superadmin session only |

Restore and purge take either `{"ids": [1, 2]}` (1 to 100 ids) or `{"all": true}`, and answer
`200 OK` with a `restored` or `purged` list and a `failed` list (`id`, `name`, `message`).

---

## Blocked Extensions Reference

### Blocked Executable Extensions

Uploading or renaming to any of these extensions is rejected. Trailing dots and spaces are ignored, so `tool.exe.` is rejected like `tool.exe`: Windows drops them when it saves the file.

| Platform | Extensions |
|----------|------------|
| Windows | `.exe`, `.msi`, `.com`, `.scr`, `.pif`, `.bat`, `.cmd`, `.vbs`, `.vbe`, `.wsh`, `.wsf`, `.ps1`, `.psm1`, `.psd1` |
| Unix/macOS | `.sh`, `.bash`, `.csh`, `.ksh`, `.zsh`, `.app`, `.command`, `.elf` |
| Java | `.jar`, `.war`, `.ear` |
| Shared libs | `.dll`, `.so`, `.dylib` |

---

## Archive Format Reference

### Blocked Archive Formats

These archive formats are rejected on upload.

`.rar`, `.7z`, `.cab`, `.iso`, `.arj`, `.lzh`, `.ace`, `.arc`, `.lz`, `.lzma`, `.zst`

### Supported Archive Formats (auto-extracted)

These formats are accepted and automatically extracted into a subfolder named after the archive stem.

`.zip`, `.tar`, `.tgz`, `.taz`, `.tar.gz`, `.tar.bz2`, `.tbz`, `.tbz2`, `.tar.xz`, `.txz`

---

## Path Normalization

All path inputs are normalized before processing:

- Trailing slashes are stripped from all inputs
- A leading `/` is stripped, so paths never start with `/`
- A path that leaves the storage root through `..` is rejected, and so is the reserved folder `.recycle-bin`
- Folder paths stored in the database use a trailing `/`

---

## HTTP Status Codes

| Code | Meaning | Common Use |
|------|---------|------------|
| 200 | OK | Successful GET, POST (non-creating), upload, rename, move, copy |
| 201 | Created | Successful folder creation, add-to-graph |
| 204 | No Content | Successful delete, remove-from-graph |
| 206 | Partial Content | Download or preview with a `Range` header |
| 400 | Bad Request | Validation error, blocked extension, invalid graph IDs |
| 403 | Forbidden | Missing permission |
| 404 | Not Found | Non-existing path, file, or graph |
| 408 | Request Timeout | An upload that stalls or runs too long |
| 409 | Conflict | Resource already exists (e.g. mkdir on existing path), or a parent folder in the path is a file |
| 413 | Content Too Large | Upload over the per-file or archive size limit (`upload_too_large`); upload, copy or cross-org move over the organization storage quota (`storage_quota_exceeded`) |
| 416 | Range Not Satisfiable | Download or preview with a `Range` past the end of the file |
| 429 | Too Many Requests | The organization already runs its maximum of uploads |
| 500 | Internal Server Error | Unexpected server error |
| 503 | Service Unavailable | No free upload slot, or storage unreachable |
