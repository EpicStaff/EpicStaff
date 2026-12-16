import { NgTemplateOutlet } from '@angular/common';
import {
    Component,
    computed,
    DestroyRef,
    effect,
    inject,
    input,
    output,
    signal,
    TemplateRef,
    untracked,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActionCode, FileAccessAction, HIDDEN_FILE_NAME } from '@shared/models';
import { catchError, EMPTY, map } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ErrorBannerComponent } from '../error-banner/error-banner.component';
import { HiddenItemLockComponent } from '../hidden-item-lock/hidden-item-lock.component';
import { SelectDropdownComponent } from '../select-dropdown/select-dropdown.component';
import { SelectDropdownHeaderAction, SelectDropdownTreeNode } from '../select-dropdown/select-dropdown.model';
import { SelectDropdownTriggerDirective } from '../select-dropdown/select-dropdown-trigger.directive';

type FileAccessState = 'allow' | 'unset' | 'deny';
type FileAccessField = 'can_list' | 'can_view' | 'can_edit' | 'can_delete';

/** One row of a machine's file access list, as the API reads and writes it. */
export interface MachineFileAccessRow {
    /** Null on a row whose file the reader can't see: it is shown by name and sent back as it is. */
    storage_file: number | null;
    can_list: FileAccessState;
    can_view: FileAccessState;
    can_edit: FileAccessState;
    can_delete: FileAccessState;
    /** `storage_file`: the file's name, given also when the reader can't see the file. */
    reference_names?: { storage_file?: string | null };
}

/** A file or folder of the storage tree the rows are picked from (the storage `tree/` nodes). */
export interface MachineFileTreeNode {
    id: number | null;
    name: string;
    path: string;
    type: 'file' | 'folder';
    children?: readonly MachineFileTreeNode[] | null;
    /** The reader's actions on the item; absent when the backend did not say (it then judges the save). */
    entity_actions_allowed?: readonly ActionCode[];
}

interface FileAccessColumn {
    action: FileAccessAction;
    field: FileAccessField;
    label: string;
    icon: string;
}

interface KnownItem {
    name: string;
    path: string;
    type: 'file' | 'folder';
    actions?: readonly ActionCode[];
}

/** A row with what the list shows for it. */
interface ListedRow {
    /** Position in `rows()`. */
    index: number;
    row: MachineFileAccessRow;
    name: string;
    path: string;
    type: 'file' | 'folder';
    /** The reader can't see the file: the row is locked. */
    hidden: boolean;
    actions?: readonly ActionCode[];
}

interface FolderDisplayRow {
    kind: 'folder';
    path: string;
    name: string;
    depth: number;
    expanded: boolean;
    hasChildren: boolean;
    /** Absent on a folder shown only to nest the rows below it. */
    entry?: ListedRow;
}

interface FileDisplayRow {
    kind: 'file';
    entry: ListedRow;
    depth: number;
}

type DisplayRow = FolderDisplayRow | FileDisplayRow;

interface TreeNode {
    name: string;
    path: string;
    type: 'file' | 'folder';
    entry?: ListedRow;
    children: TreeNode[];
}

const COLUMNS: readonly FileAccessColumn[] = [
    { action: 'list', field: 'can_list', label: 'List', icon: 'list' },
    { action: 'view', field: 'can_view', label: 'View', icon: 'eye' },
    { action: 'edit', field: 'can_edit', label: 'Edit', icon: 'edit' },
    { action: 'delete', field: 'can_delete', label: 'Delete', icon: 'trash' },
];

/**
 * A machine's file access list: files and folders × List / View / Edit / Delete, each allow, deny or unset
 * (`states: 'allow-deny'`), or only allow or unset (`states: 'allow-only'`, where deny never appears).
 * A cell may only be set to allow when the reader holds the matching action on that file or folder
 * (list / view → View; edit → Edit, and Create on a folder; delete → Delete); otherwise the cell skips allow and
 * says what is missing. What lies inside a folder is judged by the backend on save. A row whose file the reader
 * can't see is locked: shown by name, never changed or removed, and sent back in every `rowsChange`.
 * A frozen cell (`frozenCellReason` gives a text) is never changed, shows its reason on hover, and keeps its row
 * from being removed while it is set.
 */
@Component({
    selector: 'app-machine-file-access-list',
    imports: [
        AppSvgIconComponent,
        ErrorBannerComponent,
        HiddenItemLockComponent,
        MatTooltip,
        NgTemplateOutlet,
        SelectDropdownComponent,
        SelectDropdownTriggerDirective,
    ],
    templateUrl: './machine-file-access-list.component.html',
    styleUrls: ['./machine-file-access-list.component.scss'],
})
export class MachineFileAccessListComponent {
    readonly rows = input<readonly MachineFileAccessRow[]>([]);
    readonly fileTree = input<readonly MachineFileTreeNode[]>([]);
    readonly readonly = input<boolean>(false);
    /** The states a cell cycles through: allow, deny and unset, or only allow and unset. */
    readonly states = input<'allow-deny' | 'allow-only'>('allow-deny');
    /** Why a cell can't be changed; a text freezes the cell, `null` leaves it free. */
    readonly frozenCellReason = input<((row: MachineFileAccessRow, action: FileAccessAction) => string | null) | null>(
        null
    );
    /** A hover text for a cell that is not frozen; `null` shows none. A frozen cell shows its reason instead. */
    readonly cellHint = input<((row: MachineFileAccessRow, action: FileAccessAction) => string | null) | null>(null);
    /** Shown once per row, after its name. */
    readonly rowDetail = input<TemplateRef<{ $implicit: MachineFileAccessRow }> | null>(null);
    /** Shown in place of the rows when there are none. */
    readonly emptyText = input<string>('No files selected.');
    /** The backend's refusal of the last save, shown above the list. */
    readonly refusal = input<string | null>(null);
    readonly rowsChange = output<MachineFileAccessRow[]>();
    /** The picker's "Add files to storage" button. */
    readonly addFiles = output<void>();
    /** The "Remove all files" button; the host confirms, then drops every row it may. */
    readonly removeAll = output<void>();

    protected readonly pickerOpen = signal<boolean>(false);
    /** The catalog's action labels (the role editor's words); without the catalog the action codes are shown. */
    private readonly actionLabels = signal<ReadonlyMap<ActionCode, string>>(new Map());
    private readonly collapsedFolderPaths = signal<ReadonlySet<string>>(new Set());

    private readonly storageIndex = computed(() => indexTree(this.fileTree()));
    protected readonly pickerNodes = computed(() => this.storageIndex().nodes);

    private readonly listedRows = computed<ListedRow[]>(() => {
        const known = this.storageIndex().known;
        return this.rows().map((row, index) => listRow(row, index, known));
    });

    protected readonly columns = computed<readonly FileAccessColumn[]>(() => {
        if (!this.readonly()) return COLUMNS;
        // Read-only, only the columns some row sets.
        return COLUMNS.filter((column) => this.rows().some((row) => row[column.field] !== 'unset'));
    });

    protected readonly displayRows = computed(() => buildDisplayRows(this.listedRows(), this.collapsedFolderPaths()));

    protected readonly pickedFileIds = computed<number[]>(() =>
        this.listedRows().flatMap((entry) =>
            entry.type === 'file' && entry.row.storage_file !== null ? [entry.row.storage_file] : []
        )
    );

    protected readonly pickedFolderPaths = computed<string[]>(() =>
        this.listedRows()
            .filter((entry) => !entry.hidden && entry.type === 'folder')
            .map((entry) => trimSlash(entry.path))
    );

    protected readonly pickerLabel = computed(() => {
        const { folders, files } = countPicked(this.listedRows().filter((entry) => !entry.hidden));
        if (files === 0) return 'Select files';
        if (folders > 0) return `${folders} folder(s) selected (${files} files total)`;
        return `${files} file(s) selected`;
    });

    /** Some cell says which of the reader's actions it misses: only then are the catalog's labels needed. */
    private readonly namesMissingActions = computed(() =>
        this.listedRows().some(
            (entry) => !entry.hidden && COLUMNS.some((column) => this.missingActions(entry, column).length)
        )
    );

    private readonly loadActionLabels = effect(() => {
        if (!this.namesMissingActions() || this.catalogRequested) return;
        this.catalogRequested = true;
        untracked(() =>
            this.permissions
                .loadCatalog()
                .pipe(
                    map((catalog) => new Map(catalog.actions.map((action) => [action.code, action.label]))),
                    catchError(() => EMPTY),
                    takeUntilDestroyed(this.destroyRef)
                )
                .subscribe((labels) => this.actionLabels.set(labels))
        );
    });

    protected readonly addFilesAction: SelectDropdownHeaderAction = { icon: 'plus', label: 'Add files to storage' };

    private catalogRequested = false;
    private readonly permissions = inject(PermissionsService);
    private readonly destroyRef = inject(DestroyRef);

    protected onPickerSelection(detail: { fileIds: unknown[]; folderIds: (string | number)[] }): void {
        if (this.readonly()) return;
        const { known, folderIdByPath } = this.storageIndex();
        const kept = new Map(
            this.rows().flatMap((row) => (row.storage_file === null ? [] : [[row.storage_file, row] as const]))
        );
        const pickedIds: number[] = [];
        for (const raw of detail.fileIds) {
            if (typeof raw === 'number') pickedIds.push(raw);
        }
        // Folder ids of the picker are paths.
        for (const raw of detail.folderIds) {
            const id = typeof raw === 'number' ? raw : folderIdByPath.get(trimSlash(String(raw)));
            if (id !== undefined) pickedIds.push(id);
        }
        const picked = pickedIds.map((id) => kept.get(id) ?? this.newRow(id, known.get(id)));
        const pickedSet = new Set<number | null>(pickedIds);
        // Unpicking can't drop a hidden row or one with a frozen cell set.
        const unremovable = this.listedRows()
            .filter((entry) => !this.isRemovable(entry) && !pickedSet.has(entry.row.storage_file))
            .map((entry) => entry.row);
        this.rowsChange.emit([...picked, ...unremovable]);
    }

    protected toggleCell(entry: ListedRow, column: FileAccessColumn): void {
        if (this.readonly() || !this.isChangeable(entry, column)) return;
        const current = entry.row[column.field];
        const next = nextState(current, this.mayAllow(entry, column), this.states());
        if (next === current) return;
        this.emitRows((row, index) => (index === entry.index ? { ...row, [column.field]: next } : row));
    }

    /**
     * The column's state over the cells the reader may change: their common state; allow once every cell that may
     * take allow has it (the others can't); unset when mixed.
     */
    protected columnState(column: FileAccessColumn): FileAccessState {
        const changeable = this.listedRows().filter((entry) => this.isChangeable(entry, column));
        if (!changeable.length) return 'unset';
        const first = changeable[0].row[column.field];
        if (changeable.every((entry) => entry.row[column.field] === first)) return first;
        const allowable = changeable.filter((entry) => this.mayAllow(entry, column));
        return allowable.length && allowable.every((entry) => entry.row[column.field] === 'allow') ? 'allow' : 'unset';
    }

    protected toggleColumn(column: FileAccessColumn): void {
        if (this.readonly()) return;
        const anyMayAllow = this.listedRows().some(
            (entry) => this.isChangeable(entry, column) && this.mayAllow(entry, column)
        );
        this.setEverywhere([column], nextState(this.columnState(column), anyMayAllow, this.states()));
    }

    protected clearAll(): void {
        if (this.readonly()) return;
        this.setEverywhere(COLUMNS, 'unset');
    }

    protected allowAll(): void {
        if (this.readonly()) return;
        this.setEverywhere(COLUMNS, 'allow');
    }

    protected removeRow(entry: ListedRow, event: MouseEvent): void {
        event.stopPropagation();
        if (this.readonly() || !this.isRemovable(entry)) return;
        this.rowsChange.emit(this.rows().filter((_, index) => index !== entry.index));
    }

    protected onRemoveAll(event: MouseEvent): void {
        event.stopPropagation();
        if (this.readonly()) return;
        this.removeAll.emit();
    }

    protected toggleFolder(path: string, event: MouseEvent): void {
        event.stopPropagation();
        this.collapsedFolderPaths.update((paths) => {
            const next = new Set(paths);
            if (!next.delete(path)) next.add(path);
            return next;
        });
    }

    /** What the cell says: the file, the column, the state, and why it is frozen or can't allow. */
    protected cellLabel(entry: ListedRow, column: FileAccessColumn): string {
        const label = `${entry.name}, ${column.label}: ${entry.row[column.field]}`;
        const frozenReason = this.frozenReason(entry, column);
        if (frozenReason) return `${label}. ${frozenReason}`;
        const missing = this.missingActions(entry, column);
        if (entry.hidden || !missing.length) return label;
        const labels = this.actionLabels();
        const missingLabels = missing.map((action) => labels.get(action) ?? action);
        return `${label}. Allowing it needs your ${missingLabels.join(' and ')} on this ${entry.type}`;
    }

    protected columnLabel(column: FileAccessColumn): string {
        return `${column.label} for all files: ${this.columnState(column)}`;
    }

    protected isGreyed(entry: ListedRow, column: FileAccessColumn): boolean {
        return !entry.hidden && !this.mayAllow(entry, column);
    }

    /** Why the cell is frozen; null when it is not. A hidden row is locked as a whole instead. */
    protected frozenReason(entry: ListedRow, column: FileAccessColumn): string | null {
        if (entry.hidden) return null;
        return this.frozenCellReason()?.(entry.row, column.action) ?? null;
    }

    /** The hover text of the cell's wrapper: why it is frozen, else the host's hint; null for none. */
    protected cellWrapperTooltip(entry: ListedRow, column: FileAccessColumn): string | null {
        if (entry.hidden) return null;
        return this.frozenReason(entry, column) ?? this.cellHint()?.(entry.row, column.action) ?? null;
    }

    /** A row is removable unless its file is hidden or removing it would clear a frozen cell. */
    protected isRemovable(entry: ListedRow): boolean {
        if (entry.hidden) return false;
        return !COLUMNS.some((column) => entry.row[column.field] !== 'unset' && this.frozenReason(entry, column));
    }

    protected displayRowKey(row: DisplayRow): string {
        const entry = row.entry;
        if (!entry) return row.kind === 'folder' ? `folder-path:${row.path}` : '';
        return entry.hidden ? `hidden:${entry.index}` : `${row.kind}:${entry.row.storage_file}`;
    }

    /** The cell is neither on a hidden row nor frozen; the list itself may still be read-only. */
    private isChangeable(entry: ListedRow, column: FileAccessColumn): boolean {
        return !entry.hidden && !this.frozenReason(entry, column);
    }

    private mayAllow(entry: ListedRow, column: FileAccessColumn): boolean {
        return this.missingActions(entry, column).length === 0;
    }

    private missingActions(entry: ListedRow, column: FileAccessColumn): ActionCode[] {
        return missingReaderActions(column.action, entry.type, entry.actions);
    }

    private newRow(id: number, item: KnownItem | undefined): MachineFileAccessRow {
        return newMachineFileAccessRow(id, item && { type: item.type, entity_actions_allowed: item.actions });
    }

    /** Sets the columns of every cell the reader may change; an allow skips the cells that can't take it. */
    private setEverywhere(columns: readonly FileAccessColumn[], state: FileAccessState): void {
        const entries = this.listedRows();
        this.emitRows((row, index) => {
            const entry = entries[index];
            const changed = { ...row };
            for (const column of columns) {
                if (!this.isChangeable(entry, column)) continue;
                if (state !== 'allow' || this.mayAllow(entry, column)) changed[column.field] = state;
            }
            return changed;
        });
    }

    private emitRows(change: (row: MachineFileAccessRow, index: number) => MachineFileAccessRow): void {
        this.rowsChange.emit(this.rows().map(change));
    }
}

/**
 * The row of a newly added file or folder: readable by the machine (List and View allowed where the reader holds
 * View on the item), nothing more.
 */
export function newMachineFileAccessRow(
    storageFile: number,
    item: { type: 'file' | 'folder'; entity_actions_allowed?: readonly ActionCode[] } | undefined
): MachineFileAccessRow {
    const row: MachineFileAccessRow = {
        storage_file: storageFile,
        can_list: 'unset',
        can_view: 'unset',
        can_edit: 'unset',
        can_delete: 'unset',
    };
    for (const column of COLUMNS) {
        const readable = column.action === 'list' || column.action === 'view';
        const missing = missingReaderActions(column.action, item?.type ?? 'file', item?.entity_actions_allowed);
        if (readable && !missing.length) row[column.field] = 'allow';
    }
    return row;
}

/**
 * The reader's actions an allow of `action` needs on an item of `type` and `held` lacks (list / view → View; edit →
 * Edit, and Create on a folder; delete → Delete); none when `held` is unknown.
 */
export function missingReaderActions(
    action: FileAccessAction,
    type: 'file' | 'folder',
    held: readonly ActionCode[] | undefined
): ActionCode[] {
    if (!held) return [];
    const heldSet = new Set(held);
    return neededActions(action, type).filter((needed) => !heldSet.has(needed));
}

/**
 * `allow-deny`: unset → allow → deny → unset; a cell that may not allow goes unset → deny → unset.
 * `allow-only`: unset ↔ allow; a cell that may not allow stays unset.
 */
function nextState(current: FileAccessState, mayAllow: boolean, states: 'allow-deny' | 'allow-only'): FileAccessState {
    if (states === 'allow-only') return current === 'unset' && mayAllow ? 'allow' : 'unset';
    if (current === 'unset') return mayAllow ? 'allow' : 'deny';
    if (current === 'allow') return 'deny';
    return 'unset';
}

/** The reader's actions on an item that a machine's allow needs (spec: list / view → View; edit → Edit, + Create on a folder). */
function neededActions(action: FileAccessAction, type: 'file' | 'folder'): ActionCode[] {
    if (action === 'list' || action === 'view') return [ActionCode.Read];
    if (action === 'delete') return [ActionCode.Delete];
    return type === 'folder' ? [ActionCode.Update, ActionCode.Create] : [ActionCode.Update];
}

function listRow(row: MachineFileAccessRow, index: number, known: ReadonlyMap<number, KnownItem>): ListedRow {
    const referenceName = row.reference_names?.storage_file ?? null;
    if (row.storage_file === null) {
        return { index, row, name: referenceName ?? HIDDEN_FILE_NAME, path: '', type: 'file', hidden: true };
    }
    const item = known.get(row.storage_file);
    return {
        index,
        row,
        name: item?.name ?? referenceName ?? `File #${row.storage_file}`,
        path: item?.path ?? '',
        type: item?.type ?? 'file',
        hidden: false,
        actions: item?.actions,
    };
}

function trimSlash(path: string): string {
    return path.replace(/\/+$/, '');
}

function indexTree(nodes: readonly MachineFileTreeNode[]): {
    nodes: SelectDropdownTreeNode[];
    known: Map<number, KnownItem>;
    folderIdByPath: Map<string, number>;
} {
    const known = new Map<number, KnownItem>();
    const folderIdByPath = new Map<string, number>();
    const toPickerNode = (node: MachineFileTreeNode): SelectDropdownTreeNode => {
        const folderPath = trimSlash(node.path);
        if (node.id !== null) {
            known.set(node.id, {
                name: node.name,
                path: node.path,
                type: node.type,
                actions: node.entity_actions_allowed,
            });
            if (node.type === 'folder') folderIdByPath.set(folderPath, node.id);
        }
        return {
            id: node.type === 'file' && node.id !== null ? node.id : folderPath,
            name: node.name,
            type: node.type,
            children: node.type === 'folder' ? (node.children ?? []).map(toPickerNode) : undefined,
        };
    };
    return { nodes: nodes.map(toPickerNode), known, folderIdByPath };
}

function pathParts(entry: ListedRow): string[] {
    return trimSlash(entry.path || entry.name)
        .split('/')
        .filter(Boolean);
}

function countPicked(entries: readonly ListedRow[]): { folders: number; files: number } {
    const folderPaths = new Set<string>();
    let files = 0;
    for (const entry of entries) {
        if (entry.type === 'folder') {
            folderPaths.add(trimSlash(entry.path || entry.name));
            continue;
        }
        files++;
        // The folders a file sits in count as well.
        const parts = pathParts(entry);
        let current = '';
        for (const part of parts.slice(0, -1)) {
            current = current ? `${current}/${part}` : part;
            folderPaths.add(current);
        }
    }
    return { folders: folderPaths.size, files };
}

/** The visible rows nested by path (folders first, then by name), then the locked rows of hidden files. */
function buildDisplayRows(entries: readonly ListedRow[], collapsed: ReadonlySet<string>): DisplayRow[] {
    const root: TreeNode[] = [];
    const folders = new Map<string, TreeNode>();
    const folderChain = (parts: string[]): TreeNode[] => {
        let children = root;
        let path = '';
        for (const part of parts) {
            path = path ? `${path}/${part}` : part;
            let folder = folders.get(path);
            if (!folder) {
                folder = { name: part, path, type: 'folder', children: [] };
                folders.set(path, folder);
                children.push(folder);
            }
            children = folder.children;
        }
        return children;
    };

    for (const entry of entries) {
        if (entry.hidden) continue;
        const parts = pathParts(entry);
        if (!parts.length) continue;
        const parent = folderChain(parts.slice(0, -1));
        if (entry.type === 'folder') {
            const path = parts.join('/');
            let folder = folders.get(path);
            if (!folder) {
                folder = { name: parts[parts.length - 1], path, type: 'folder', children: [] };
                folders.set(path, folder);
                parent.push(folder);
            }
            folder.entry = entry;
            folder.name = entry.name || folder.name;
            continue;
        }
        parent.push({ name: entry.name, path: parts.join('/'), type: 'file', entry, children: [] });
    }

    const out: DisplayRow[] = [];
    const flatten = (nodes: TreeNode[], depth: number): void => {
        for (const node of [...nodes].sort(compareNodes)) {
            if (node.type === 'file') {
                if (node.entry) out.push({ kind: 'file', entry: node.entry, depth });
                continue;
            }
            const expanded = !collapsed.has(node.path);
            out.push({
                kind: 'folder',
                path: node.path,
                name: node.name,
                depth,
                expanded,
                hasChildren: node.children.length > 0,
                entry: node.entry,
            });
            if (expanded) flatten(node.children, depth + 1);
        }
    };
    flatten(root, 0);
    for (const entry of entries) {
        if (entry.hidden) out.push({ kind: 'file', entry, depth: 0 });
    }
    return out;
}

function compareNodes(left: TreeNode, right: TreeNode): number {
    if (left.type !== right.type) return left.type === 'folder' ? -1 : 1;
    return left.name.localeCompare(right.name, undefined, { sensitivity: 'base' });
}
