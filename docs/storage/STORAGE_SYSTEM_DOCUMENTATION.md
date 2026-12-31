# Storage System Documentation

## Architecture and System-Level Reference for Developers

This document covers the EpicStaff storage system architecture, data models, security model, and execution-time SDK integration.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [Architecture](#2-architecture)
3. [Data Models](#3-data-models)
   - [StorageFile](#storagefile)
   - [GraphStorageFile](#graphstoragefile)
   - [SessionStorageFile](#sessionstoragefile)
4. [DB Sync Layer (StorageFileSync)](#4-db-sync-layer-storagefilesync)
5. [File Validation Pipeline (FileValidator)](#5-file-validation-pipeline-filevalidator)
6. [Archive Handling Flow](#6-archive-handling-flow)
7. [Cross-Org Operations](#7-cross-org-operations)
8. [Path Normalization](#8-path-normalization)
9. [Security](#9-security)
10. [Key Files](#10-key-files)
11. [Docker Infrastructure](#11-docker-infrastructure)

---

## 1. System Overview

EpicStaff Storage is an org-scoped file management system backed by S3-compatible object storage. It provides REST APIs for file CRUD, archive handling, graph-file linking, and an SDK for use within flow execution (Python nodes).

Storage also integrates with the agent system (`AgentDefinition`) via Surfaces: a `Surface`/`InlineSurface`/`AgentInlineSurface` can grant an agent per-file access (`can_list` / `can_view` / `can_edit` / `can_delete`) to specific `StorageFile` records, separately from the files attached to a flow. See [agent-definitions.md](../agents/agent-definitions.md).

All file operations are namespaced per organization. The REST API layer (`StorageAPIView`) checks storage permissions: the caller's FILES permission in the active organization. `StorageManager` checks no permissions. Flow code that uses the storage SDK is limited to the paths in `STORAGE_ALLOWED_PATHS` with the actions its node grants, plus the run's own folder, and Surface storage grants decide which files an agent is given (see [Architecture](#2-architecture)).

---

## 2. Architecture

```
Frontend (Angular)
    │
    ▼
StorageAPIView (REST endpoints)        SessionViewSet.output_files()
    │                                        │
    ▼                                        ▼
StorageManager                         SessionStorageFile queries
  ├─ org isolation (org_{id}/ prefix)
  ├─ archive auto-extraction
  ├─ DB sync (StorageFileSync)
  │
  ▼
AbstractStorageBackend
  └─ S3StorageBackend (boto3)

Storage SDK (EpicStaffStorage)
  └─ Used by Python nodes during flow execution
  └─ Direct S3 access with path allowlist

Surface storage grants (SurfaceStorageItem / InlineSurfaceStorageItem / AgentInlineSurfaceStorageItem)
  └─ Per-file grants (can_list/can_view/can_edit/can_delete) attached to an agent's Surface;
     the separate flags are not enforced on tool code, see below
  └─ Resolved to s3_refs on AgentSpec, dispatched to the agent microservice
```

**StorageManager** is the central org-aware service. It wraps every backend operation with org isolation and DB sync (authorization is enforced upstream at the REST API layer, not in the manager). Views never call the backend directly.

**AbstractStorageBackend** defines the interface. `S3StorageBackend` is the sole production implementation (RustFS by default, or any S3-compatible service). Tests exercise the same interface against `InMemoryStorageBackend`, a fake that mirrors S3 semantics.

**StorageFileSync** keeps the `StorageFile` DB table consistent with actual storage mutations. It is called by `StorageManager` after every mutating operation.

**EpicStaffStorage SDK** is used inside flow execution (Python nodes). It operates with direct S3 access and is constrained by an allowlist of permitted paths (`STORAGE_ALLOWED_PATHS`).

**Surface storage grants** are a separate, file-level access mechanism for the agent system: `SurfaceStorageItem`, `InlineSurfaceStorageItem`, and `AgentInlineSurfaceStorageItem` each attach per-file permissions (`can_list`/`can_view`/`can_edit`/`can_delete`, each `allow`/`unset`/`deny`) to a `Surface`. `django_app` puts the files with at least one `allow` into the session payload, and crew's `AgentTaskService._build_agent_spec` passes them as `s3_refs` on the `AgentSpec` sent to the `agent` microservice. The agent reads and writes them through its python tools, which use the `EpicStaffStorage` SDK with these files as `STORAGE_ALLOWED_PATHS`. The separate `can_*` flags are only told to the model in its file list: tool code can do every action on a listed file.

---

## 3. Data Models

All models live in `tables/models/graph_models.py`.

### StorageFile

Represents a single file or folder record within an organization's storage space.

| Field | Type | Notes |
|-------|------|-------|
| `org` | FK → Organization | CASCADE delete |
| `path` | CharField(max_length=1000) | Org-relative, never starts with `/` |
| `name` | CharField(max_length=255) | Last path segment, used by search |
| `item_type` | CharField | `file` or `folder` |
| `size` | BigIntegerField | Null for folders and when unknown |
| `s3_modified` | DateTimeField | Null when unknown |
| `is_system` | BooleanField | True for files the platform writes itself |
| `parent_path` | CharField(max_length=1000) | Folder the entry is in, `""` at the root |
| `created_at` | DateTimeField | auto_now_add |
| `updated_at` | DateTimeField | auto_now |

- Also has the author, last-edit and soft-delete fields
- Unique constraint: `(org, path)` among rows that are not in the recycle bin
- Indexes: `(org, path)` and `(org, parent_path)`
- Folder paths stored with trailing `/` (e.g., `reports/`)
- File paths stored without trailing `/` (e.g., `reports/data.csv`)

### GraphStorageFile

M2M link between a Graph (flow definition) and a StorageFile. Tracks which files are associated with a flow at design time.

| Field | Type | Notes |
|-------|------|-------|
| `graph` | FK → Graph | CASCADE, related_name=`"storage_files"` |
| `storage_file` | FK → StorageFile | CASCADE, related_name=`"graph_storage_files"` |
| `added_at` | DateTimeField | auto_now_add |

- Unique constraint: `(graph, storage_file)`

### SessionStorageFile

Tracks output files generated during a specific flow session execution. Used by `SessionViewSet.output_files()` to return files produced by a run.

| Field | Type | Notes |
|-------|------|-------|
| `session` | FK → Session | CASCADE, related_name=`"storage_files"` |
| `storage_file` | FK → StorageFile | CASCADE, related_name=`"session_storage_files"` |
| `added_at` | DateTimeField | auto_now_add |

- Unique constraint: `(session, storage_file)`

---

## 4. DB Sync Layer (StorageFileSync)

Located at `tables/services/storage_service/db_sync.py`. Keeps the `StorageFile` table in sync with actual storage mutations. Called by `StorageManager` after every operation — never called directly from views.

| Method | Behavior |
|--------|----------|
| `on_upload(org_id, path, size)` | Create or update the file row, and create the rows of its parent folders |
| `on_mkdir(org_id, path)` | Create the folder row and the rows of its parent folders |
| `on_bulk_upload(org_id, files, folders)` | Upsert many `(path, size)` file rows plus folder rows in two INSERTs |
| `on_soft_delete(org_id, path)` | A user's delete: move the file, or the folder with everything in it, to the recycle bin and remove the links to flows, sessions and surfaces |
| `on_delete(org_id, path)` | Delete the rows for good, for a cross-org move source and for files deleted by a run: exact match, or everything with that prefix (folder delete) |
| `on_move(org_id, src, dst)` | Update path; if no exact match, bulk-update all paths under prefix via `Concat+Substr` |

Copy and cross-org move have no sync method of their own: the manager records the copied rows through `quota.record_files_within_quota` (see §7).

**Agent and sandbox writes** arrive as `storage_mutations` events (`RedisPubSub.storage_mutations_handler`). Each write is recorded at the size S3 reports (`StorageManager.record_external_write` → backend `head_file`: one request, 2 s connect / 5 s read, no retries, because the handler runs on the shared pub/sub listener thread). If that lookup fails, the row is still written without a size; a write whose object is gone is skipped. A mutation that fails is logged and skipped, and the rest of the batch and the session's `session:{id}:storage_mutations` Redis set are still updated. Agent writes are not quota-checked (the bytes are already stored); an organization left over its quota is logged.

**Folder delete** works by prefix matching: if no exact `path` match exists, all records whose `path` starts with `{path}/` are deleted. This handles recursive folder removal without requiring a tree walk.

**Folder move** uses `Concat+Substr` to rewrite the prefix portion of all matching paths in a single bulk update, avoiding N+1 queries.

---

## 5. File Validation Pipeline (FileValidator)

Located at `tables/validators/file_upload_validator.py`. The name checks apply to uploads and renames; `validate()` runs all of them for knowledge document uploads, and storage uploads inspect archives with the same `inspect_archive()` (§6).

### Blocked Executable Extensions

**Windows:** `.exe`, `.msi`, `.com`, `.scr`, `.pif`, `.bat`, `.cmd`, `.vbs`, `.vbe`, `.wsh`, `.wsf`, `.ps1`, `.psm1`, `.psd1`

**Unix/macOS:** `.sh`, `.bash`, `.csh`, `.ksh`, `.zsh`, `.app`, `.command`, `.elf`

**Java:** `.jar`, `.war`, `.ear`

**Shared libraries:** `.dll`, `.so`, `.dylib`

### Blocked Archive Formats

`.rar`, `.7z`, `.cab`, `.iso`, `.arj`, `.lzh`, `.ace`, `.arc`, `.lz`, `.lzma`, `.zst`

Only ZIP and TAR archives are accepted. All other archive formats are rejected with the message "Use ZIP or TAR instead."

### Validation Steps

1. Check if file has a blocked archive extension → reject with "Use ZIP or TAR instead"
2. Check if file has a blocked executable extension → reject
3. If file is a ZIP or TAR archive → scan the directory listing for executable entries (no extraction performed) → reject if found

### Rename Validation

The rename serializer additionally validates that the destination filename does not have an executable extension.

---

## 6. Archive Handling Flow

When a ZIP or TAR file is uploaded, it is automatically extracted rather than stored as-is (`upload/archive_upload.upload_archive`).

1. The name decides the route (`archive_unpacking/names.is_archive_name`) — document formats that use ZIP internally (e.g., `.docx`, `.xlsx`) are explicitly excluded
2. The body is buffered (up to `DJANGO_MAX_ARCHIVE_FILE_SIZE`, spilling to disk past one part)
3. `archive_unpacking/inspection.inspect_archive()` checks the whole archive before anything is written (password-protected, damaged, zip-slip, links, executables, entry count, declared size vs. free quota); bytes without an archive signature are stored as a plain file instead
4. `_reserve_folder()` claims a subfolder named after the archive stem with a conditional marker write (e.g., `data.zip` → `data/`); a taken name auto-increments: `data` → `data (1)` → `data (2)`
5. `upload/archive_members.ArchiveMemberUploader.upload()` streams the members into it, a few PUTs in parallel, counting the real inflated bytes
6. `quota.record_files_within_quota()` writes all rows under the org lock; any failure removes exactly the objects this upload created. When the files do not fit, it first purges the oldest recycle bin entries if the caller may (see [Storage Backend Guide](STORAGE_BACKEND_GUIDE.md#upload-limits))

### Document Extensions Treated as Regular Files (Not Extracted)

`.xlsx`, `.xlsm`, `.xltx`, `.docx`, `.docm`, `.dotx`, `.pptx`, `.pptm`, `.ppsx`, `.potx`, `.ods`, `.odt`, `.odp`, `.odg`, `.odf`, `.ots`, `.ott`, `.otp`, `.epub`, `.apk`, `.jar`, `.war`, `.xpi`

These formats use ZIP internally but represent document containers, not archives of arbitrary files.

**Note:** `.jar` and `.war` also appear in the blocked executable extensions list. Since upload validation runs first, these formats are rejected before the archive detection step. They appear in both lists as a defense-in-depth measure.

---

## 7. Cross-Org Operations

Cross-org operations are restricted to a **superadmin** signed in with a session (not an API key), enforced at the REST API layer (`StorageAPIView`).

### `copy_cross_org`

- Uses server-side S3 copy (no data round-trip through application server)
- Same path as a same-org `copy`: the copied rows get the sizes S3 reports for the copied objects (not the source rows, which may predate size tracking) and are written by `record_files_within_quota` under the destination org's lock. Over quota, after purging the recycle bin where the caller may, the copied objects are deleted again (one batched `DeleteObjects` per 1000 keys, exactly the keys this copy created) and `413` is raised. If a single `copy_object` fails midway, the objects already copied are deleted and the original error propagates. An unlocked pre-check on the source rows rejects the obvious cases before anything is copied.

### `move_cross_org`

- **Non-atomic**: copy happens first, then delete. If the delete step fails, the file exists in both orgs. No automatic rollback.
- Copies exactly like `copy_cross_org` (quota-checked, `413` leaves the source untouched), then deletes the source objects and their rows.

Authorization (superadmin) is enforced at the API layer; the `StorageManager` performs no permission checks.

---

## 8. Path Normalization

| Layer | Behavior |
|-------|----------|
| Serializers | Strip trailing slashes from all input paths |
| Internal storage keys | `org_{org_id}/{relative_path}` |
| DB folder records | Stored with trailing `/` (e.g., `reports/`) |
| DB file records | Stored without trailing `/` (e.g., `reports/data.csv`) |
| SDK paths | Auto-prefixed with `STORAGE_ORG_PREFIX` env var |
| SDK traversal protection | `sanitize_storage_path` rejects a null byte, turns `\` into `/`, removes a leading `/`, then normalizes with `posixpath.normpath` and rejects a result that is `..` or starts with `../` |
| Django storage service | The same `sanitize_storage_path` check on request paths (serializers), upload names, archive member names and every caller-supplied path `S3StorageBackend` turns into a key (`_full_path`) |

---

## 9. Security

| Control | Mechanism |
|---------|-----------|
| Org isolation | All storage keys namespaced under `org_{id}/`; every request scoped to the active org, cross-org transfer superadmin-only |
| Executable blocking | Upload and rename reject known executable extensions via `FileValidator` |
| Archive scanning | ZIP/TAR contents inspected for executable entries without extraction |
| Password-protected archives | Rejected at upload time before extraction begins |
| Path traversal protection | `sanitize_storage_path` (`shared/epicstaff_storage/path_safety.py`), used by the Django storage service and the SDK, rejects a null byte and turns `\` into `/`. Request paths and SDK paths may start with `/`, which is removed first (root-relative). It then applies `posixpath.normpath` and rejects any result that is `..` or starts with `../`. File names, archive member names and S3 keys must not start with `/` and are rejected if they do. |
| Authorization | Enforced at the REST API layer: `IsAuthenticated` + `HasOrgPermission(FILES)` + active-org membership (`StorageAPIView`) |
| SDK allowlist | Flow execution constrains file access to the paths in `STORAGE_ALLOWED_PATHS` and the actions in `STORAGE_ALLOWED_ACTIONS`; the policy of the run's temporary storage credential enforces the same limits |

---

## 10. Key Files

| File | Purpose |
|------|---------|
| `tables/views/storage_views.py` | REST API endpoints (`StorageAPIView`) |
| `tables/serializers/storage_serializers.py` | Request validation and response serialization |
| `tables/swagger_schemas/storage_schema.py` | OpenAPI/Swagger schema definitions |
| `tables/models/graph_models.py` | `StorageFile`, `GraphStorageFile`, `SessionStorageFile` models |
| `tables/services/storage_service/manager.py` | `StorageManager` (org-aware wrapper) |
| `tables/services/storage_service/base.py` | `AbstractStorageBackend` interface |
| `tables/services/storage_service/s3_backend.py` | S3 backend |
| `tables/services/storage_service/db_sync.py` | `StorageFileSync` (DB sync layer) |
| `tables/services/storage_service/dataclasses.py` | `FileListItem`, `FileInfo`, `FolderInfo`, etc. |
| `tables/services/storage_service/quota.py` | Org storage quota: free bytes, row writes under the org lock |
| `tables/services/storage_service/upload/` | Streaming upload: plain file, archive, archive member writes, admission gate, upload limits |
| `tables/services/storage_service/archive_unpacking/` | Archive routing by name, inspection, bounded readers, member extraction (no storage writes) |
| `tables/views/storage_upload_stream_view.py` | Raw ASGI handler of `POST /api/storage/upload/stream` |
| `tables/validators/file_upload_validator.py` | `FileValidator` (upload security) |
| `shared/epicstaff_storage/storage.py` | Storage SDK for flow execution |
| `shared/epicstaff_storage/path_safety.py` | `sanitize_storage_path` (path traversal check shared by Django and the SDK) |
| `tables/views/views.py` | `SessionViewSet.output_files` endpoint |

---

## 11. Docker Infrastructure

Storage infrastructure is defined in `src/docker-compose.yaml`.

| Service | Image | Purpose |
|---------|-------|---------|
| `storage` | `rustfs/rustfs:1.0.4` (pinned by digest) | S3-compatible object storage (RustFS), volume `storage_data` |
| `storage-init` | `curlimages/curl:8.23.0` (pinned by digest) | One-shot container that creates the two buckets and the public-read policy for avatars on startup (SigV4-signed `curl`) |

`django_app`, `knowledge_new`, `sandbox_new` and `sandbox_worker` depend on `storage` being healthy before starting.

### Configuration Environment Variables

The sandbox sets these in the user-code process env for storage-enabled executions. They are separate from the service-level `STORAGE_HOST` / `STORAGE_USER` / … variables in `.env` (see the [Storage Backend Guide](STORAGE_BACKEND_GUIDE.md)).

| Variable | Purpose |
|----------|---------|
| `STORAGE_ENDPOINT` | S3 endpoint URL |
| `STORAGE_ACCESS_KEY` | Scoped access key minted by `django_app` (MinIO Admin API service account) — one per Test-run execution, one per realtime chat, and one per storage grant and flow in a session; revoked when its owner reaches a terminal state. See [Storage Backend Guide](STORAGE_BACKEND_GUIDE.md) → Service Account Credential Management. |
| `STORAGE_SECRET_KEY` | Secret for that scoped key |
| `STORAGE_BUCKET_NAME` | Target bucket name |
| `STORAGE_ORG_PREFIX` | Org prefix used by SDK (set per execution context) |
| `STORAGE_ALLOWED_PATHS` | JSON array of allowed paths for SDK access |
| `STORAGE_OWN_PATHS` | JSON array of the run's own folders, where every action is allowed |
| `STORAGE_ALLOWED_ACTIONS` | JSON array of the actions allowed outside the own folders |
