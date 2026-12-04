import { ActionCode, AuthorshipFields } from '@shared/models';

// Also built client-side from other shapes (e.g. picker tree nodes), so the read-only author,
// creation time and last-edit fields are optional.
export interface StorageItem extends Partial<AuthorshipFields> {
    id?: number | null;
    name: string;
    path: string;
    type: 'file' | 'folder';
    is_empty?: boolean;
    size?: number;
    modified?: string;
    children?: StorageItem[];
    isExpanded?: boolean;
    /** Read-only ISO 8601 creation time; null for implied folders and untracked entries. */
    created_at?: string | null;
    /** The caller's actions on this item (a folder may list Create); absent on an item built locally. */
    entity_actions_allowed?: ActionCode[];
    /** A folder shown by name only: the caller may pass through it to items below. */
    limited?: boolean;
    /** A folder shown by name only that the caller may upload into (a drop box). */
    upload_only?: boolean;
}

export interface StorageFileRecord extends AuthorshipFields {
    id: number;
    path: string;
    name: string;
    item_type: 'file' | 'folder';
    size: number | null;
    s3_modified: string | null;
    is_system: boolean;
    parent_path: string;
    created_at: string;
    updated_at: string;
    /** The caller's actions on this item (a folder may list Create). */
    entity_actions_allowed?: ActionCode[];
}

export interface StorageTreeNode extends AuthorshipFields {
    id: number | null;
    name: string;
    path: string;
    type: 'file' | 'folder';
    size: number;
    modified: string | null;
    children: StorageTreeNode[] | null;
    /** Read-only ISO 8601 creation time; null for implied folders and untracked entries. */
    created_at: string | null;
    /** The caller's actions on this item (a folder may list Create); absent on an item built locally. */
    entity_actions_allowed?: ActionCode[];
    /** A folder shown by name only: the caller may pass through it to items below. */
    limited?: boolean;
    /** A folder shown by name only that the caller may upload into (a drop box). */
    upload_only?: boolean;
}

export interface StorageTreeResponse {
    path: string;
    truncated: boolean;
    tree: StorageTreeNode;
}

export interface StorageGraph {
    id: number;
    name: string;
}

export interface StorageItemInfo extends StorageItem {
    content_type?: string;
    created?: string;
    etag?: string;
    graphs?: StorageGraph[];
}

export interface StorageFileUploadResult {
    type: 'file';
    path: string;
    size: number;
}

export interface StorageArchiveUploadResult {
    type: 'archive';
    extracted: string[];
}

export type StorageUploadResult = StorageFileUploadResult | StorageArchiveUploadResult;

export interface UploadedFile {
    file: File;
    result: StorageUploadResult;
}

export interface UploadFailure {
    file: File;
    error: unknown;
}

/** Result of a multi-file upload: each file is in exactly one list. */
export interface StorageUploadBatchResult {
    uploaded: UploadedFile[];
    failed: UploadFailure[];
}

/** A recycle-bin entry (a file, or a folder whose path ends with "/") the server permanently deleted to make room for a write. */
export interface RecycleBinPurgedEntry {
    /** Path of the purged bin entry; null when the user isn't allowed to read files. */
    name: string | null;
    /** Bytes freed. */
    size: number;
}

/**
 * Part of every storage write that can hit the quota: when the write didn't fit, the server purges
 * the oldest recycle-bin entries and lists them here (empty when nothing was purged).
 */
export interface StorageWriteResponse {
    recycle_bin_purged: RecycleBinPurgedEntry[];
}

/** Response of POST storage/copy/. */
export type StorageCopyResponse = StorageWriteResponse;

export interface StorageUsageItem {
    id: number;
    name: string;
}

/**
 * Where storage items are linked, for one kind of resource. `used` is always accurate; `items` is
 * empty when the user may not read that kind, so it cannot tell "unused" from "hidden".
 */
export interface StorageUsageGroup {
    used: boolean;
    items: StorageUsageItem[];
}

/** Response of POST storage/usage/: links to flows, surfaces and agents under the given paths. */
export interface StorageUsage {
    flows: StorageUsageGroup;
    surfaces: StorageUsageGroup;
    agents: StorageUsageGroup;
}

/** Response of POST storage/upload/stream: `size` for a file, `extracted` for an unpacked archive. */
export interface StorageStreamUploadResponse extends StorageWriteResponse {
    status: 'DONE';
    path: string;
    size?: number;
    extracted?: string[];
}

/** How one file of a batch ended: its result, or the error it failed with. */
export type StorageUploadOutcome =
    | { ok: true; file: File; result: StorageUploadResult }
    | { ok: false; file: File; error: unknown };

/** GET storage/upload-limits/: sizes in bytes. */
export interface StorageUploadLimits {
    /** Null when plain files are not capped. */
    max_file_size: number | null;
    /** Size cap for archives (see isArchiveForLimits). */
    max_archive_size: number;
    /** Free space left in the organization's storage. */
    free_bytes: number;
    /** Archive suffixes, lower-case with a leading dot (".tar.gz"). */
    archive_suffixes: string[];
    /** Extensions that are never archives, even with an archive suffix (".docx"). */
    document_extensions: string[];
}

export interface SessionOutputFile {
    id: number;
    path: string;
    name: string;
    added_at: string;
    size?: number;
}

export interface GraphFileRecord {
    id: number;
    graph_id: number;
    path: string;
    added_at: string;
}

export type StorageAction = 'read' | 'write' | 'read_write';

export interface ProjectStorageConfig {
    enabled: boolean;
    action: StorageAction;
    files: string[];
}
