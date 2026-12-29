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
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { ActionCode, FileAccessAction, HIDDEN_FILE_NAME } from '@shared/models';
import { coversPath, decidingRow, escapeHtml, fileAccessActionApplies, joinLabels } from '@shared/utils';
import { catchError, EMPTY, map } from 'rxjs';

import { PermissionsService } from '../../../services/auth/permissions.service';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { ConfirmationDialogData, ConfirmationDialogService } from '../cofirm-dialog';
import { ErrorBannerComponent } from '../error-banner/error-banner.component';
import { HelpTooltipComponent } from '../help-tooltip/help-tooltip.component';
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
    /** Read-only summaries: rows or surfaces the reader can't see change what this row shows. */
    affected_by_hidden?: boolean;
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

/**
 * What removing the row of an item inside a folder changes in what the list gives the item: the folder row deciding it
 * then gives its own state. Actions are column labels; only those that exist on the item are named.
 */
export interface MachineFileAccessReset {
    /** The item as named in the list; a folder's ends in "/". */
    itemName: string;
    /** The folder row deciding the item afterwards; null when it is a row the reader can't see. */
    folderPath: string | null;
    /** Allowed by the folder row, not by the item's own row. Empty when the folder row is hidden. */
    gained: readonly string[];
    /** Allowed by the item's own row, not by the folder row. Empty when the folder row is hidden. */
    lost: readonly string[];
    /** Denied by the item's own row, not by the folder row. Empty when the folder row is hidden. */
    cleared: readonly string[];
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

/** A row placed in the storage tree: what decides the items below it. */
interface PlacedRow {
    path: string;
    type: 'file' | 'folder';
    hidden: boolean;
    row: MachineFileAccessRow;
}

/** What decides an item without its own row: the nearest folder row above it, or a row the reader can't see. */
type Decider = { kind: 'row'; folderPath: string; access: MachineFileAccessRow } | { kind: 'hidden-row' };

interface FolderDisplayRow {
    kind: 'folder';
    path: string;
    name: string;
    depth: number;
    expanded: boolean;
    hasChildren: boolean;
    /** Absent on a folder shown only to nest the rows below it. */
    entry?: ListedRow;
    /** On a folder without its own row: what decides it; null when nothing does. */
    decider?: Decider | null;
    /** A row the reader can see inside the folder holds other ticks than the folder's own row. */
    itemsInsideDiffer?: boolean;
    /** The lines shown under the row. */
    notes: string[];
}

interface FileDisplayRow {
    kind: 'file';
    entry: ListedRow;
    depth: number;
    notes: string[];
}

type DisplayRow = FolderDisplayRow | FileDisplayRow;

/** A question before rows are removed: a reset to a folder, or a removal of allows the reader could not give back. */
interface RemovalQuestion {
    kind: 'reset' | 'remove';
    dialog: ConfirmationDialogData;
}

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

const HIDDEN_DECIDER_NOTE = "from a folder you can't see";
const AFFECTED_BY_HIDDEN_NOTE = "Affected by access you can't see";
const FOLDER_RULE_HELP =
    'Ticks on a folder apply to everything inside it, also to files added later. A row inside a folder decides for ' +
    'its own file or folder and what lies inside it.';
/** What Edit and Delete on a folder give. */
const FOLDER_CELL_HINTS: Partial<Record<FileAccessAction, string>> = {
    edit: 'Change and add files anywhere inside',
    delete: 'Delete files anywhere inside; files closed below stay',
};

/**
 * A machine's file access list: files and folders × List / View / Edit / Delete, each allow, deny or unset
 * (`states: 'allow-deny'`), or only allow or unset (`states: 'allow-only'`, where deny never appears). Only an
 * allow gives; List exists only on folders. An item's own row decides it; an item without one shows, greyed, what
 * the nearest folder row above it decides.
 * Giving needs the reader's matching action on the item (list / view → View; edit → Edit, and Create on a folder;
 * delete → Delete): without it a cell can't be ticked, and a deny can't be cleared (it gives what it held back).
 * Taking away is always possible; without the action the reader confirms first, as they could not undo it. The bulk
 * controls change only cells the reader holds. What lies inside a folder is judged by the backend on save.
 * A row added inside a folder starts as a copy of the folder row that decided it, so adding it changes nothing.
 * Removing a row inside a folder resets the item to that folder: with `resetQuestion`, the reader confirms first when
 * the reset changes what the item is allowed or denied. Removing a row no folder row decides afterwards drops its
 * allows: the reader confirms first those they could not give back. Unpicking rows in the picker asks the same, in
 * one question. A row holding a deny the reader could not clear can't be removed.
 * A row whose file the reader can't see is locked: shown by name, never changed or removed, and sent back in every
 * `rowsChange`. A frozen cell (`frozenCellReason` gives a text) is never changed, shows its reason on hover, and
 * keeps its row from being removed while it is set.
 */
@Component({
    selector: 'app-machine-file-access-list',
    imports: [
        AppSvgIconComponent,
        ErrorBannerComponent,
        HelpTooltipComponent,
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
    /**
     * Tree paths (a folder's ending in "/") of items whose nearest deciding row is one the reader can't see: hidden
     * rows have no path, so only the host knows. Such an item is told to be decided by a folder the reader can't see.
     */
    readonly pathsDecidedByHiddenRows = input<readonly string[]>([]);
    /**
     * The question asked before a reset that changes what the item is allowed, or is decided by a row the reader can't
     * see; `null` resets at once.
     */
    readonly resetQuestion = input<((reset: MachineFileAccessReset) => ConfirmationDialogData) | null>(null);
    readonly rowsChange = output<MachineFileAccessRow[]>();
    /** The picker's "Add files to storage" button. */
    readonly addFiles = output<void>();
    /** The "Remove all files" button, with the rows the reader may not remove; the host confirms, then keeps only those. */
    readonly removeAll = output<MachineFileAccessRow[]>();

    private readonly picker = viewChild<SelectDropdownComponent>('picker');

    protected readonly pickerOpen = signal<boolean>(false);
    /** The catalog's action labels (the role editor's words); without the catalog the action codes are shown. */
    private readonly actionLabels = signal<ReadonlyMap<ActionCode, string>>(new Map());
    private readonly collapsedFolderPaths = signal<ReadonlySet<string>>(new Set());
    /** The rows added here, by file id: the path of the folder row each was copied from. */
    private readonly copiedFromPaths = signal<ReadonlyMap<number, string>>(new Map());

    private readonly storageIndex = computed(() => indexTree(this.fileTree()));
    protected readonly pickerNodes = computed(() => this.storageIndex().nodes);

    private readonly listedRows = computed<ListedRow[]>(() => {
        const known = this.storageIndex().known;
        return this.rows().map((row, index) => listRow(row, index, known));
    });

    protected readonly columns = computed<readonly FileAccessColumn[]>(() => {
        if (!this.readonly()) return COLUMNS;
        // Read-only, only the columns some row sets.
        return COLUMNS.filter((column) =>
            this.listedRows().some((entry) => hasCell(entry, column) && entry.row[column.field] !== 'unset')
        );
    });

    protected readonly displayRows = computed<DisplayRow[]>(() => {
        const entries = this.listedRows();
        const hiddenDecided = this.pathsDecidedByHiddenRows();
        const copiedFrom = this.copiedFromPaths();
        const differingFolders = foldersWithDifferingItems(entries);
        return buildDisplayRows(entries, this.collapsedFolderPaths()).map((displayRow) => {
            const entry = displayRow.entry;
            if (displayRow.kind === 'folder' && !entry) {
                const decider = deciderOf(`${displayRow.path}/`, entries, hiddenDecided);
                return { ...displayRow, decider, notes: decider ? [deciderNote(decider)] : [] };
            }
            const storageFile = entry?.row.storage_file ?? null;
            const copiedFromPath = storageFile === null ? undefined : copiedFrom.get(storageFile);
            const notes = [
                ...(copiedFromPath ? [`Copied from ${copiedFromPath}`] : []),
                ...(entry?.row.affected_by_hidden ? [AFFECTED_BY_HIDDEN_NOTE] : []),
            ];
            if (displayRow.kind === 'file') return { ...displayRow, notes };
            return { ...displayRow, notes, itemsInsideDiffer: differingFolders.has(asFolderPath(displayRow.path)) };
        });
    });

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
            (entry) =>
                !entry.hidden && COLUMNS.some((column) => hasCell(entry, column) && !this.mayAllow(entry, column))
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
    protected readonly folderRuleHelp = FOLDER_RULE_HELP;

    private catalogRequested = false;
    private readonly permissions = inject(PermissionsService);
    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly destroyRef = inject(DestroyRef);

    protected onPickerSelection(detail: { fileIds: unknown[]; folderIds: (string | number)[] }): void {
        if (this.readonly()) return;
        const { folderIdByPath } = this.storageIndex();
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
        const pickedSet = new Set<number | null>(pickedIds);
        const unpicked = this.listedRows().filter((entry) => !pickedSet.has(entry.row.storage_file));
        // Unpicking can't drop a hidden row or one with a frozen cell set.
        const unremovable = unpicked.filter((entry) => !this.isRemovable(entry));
        const placed: PlacedRow[] = [
            ...this.listedRows().filter((entry) => pickedSet.has(entry.row.storage_file)),
            ...unremovable,
        ];
        const questions = unpicked
            .filter((entry) => this.isRemovable(entry))
            .flatMap((entry) => this.removalQuestion(entry, placed) ?? []);
        const { added, copiedFrom } = this.addedRows(
            pickedIds.filter((id) => !kept.has(id)),
            [...placed]
        );
        const picked = pickedIds.flatMap((id) => {
            const pickedRow = kept.get(id) ?? added.get(id);
            return pickedRow ? [pickedRow] : [];
        });
        this.confirmThen(
            combinedQuestion(questions),
            () => {
                this.copiedFromPaths.set(copiedFrom);
                this.rowsChange.emit([...picked, ...unremovable.map((entry) => entry.row)]);
            },
            // The picker keeps what was saved in it: show the rows' picks again.
            () => this.picker()?.selected.set(this.pickedFileIds())
        );
    }

    /**
     * The reader holding the action cycles the cell freely. Without it they may only take away (allow → unset, unset →
     * deny), each after confirming, as they could not undo it; a deny stays, as clearing it would give.
     */
    protected toggleCell(entry: ListedRow, column: FileAccessColumn): void {
        if (this.readonly() || !this.isEditable(entry, column)) return;
        const current = entry.row[column.field];
        if (this.mayAllow(entry, column)) {
            this.setCell(entry, column, nextState(current, this.states()));
            return;
        }
        const narrowed = narrowedState(current, this.states());
        if (!narrowed) return;
        this.confirmation
            .confirm(narrowingQuestion(entry, column, narrowed))
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result === true) this.setCell(entry, column, narrowed);
            });
    }

    /** The column's state over the cells the bulk controls change: their common state; unset when mixed. */
    protected columnState(column: FileAccessColumn): FileAccessState {
        const changeable = this.listedRows().filter((entry) => this.isBulkChangeable(entry, column));
        if (!changeable.length) return 'unset';
        const first = changeable[0].row[column.field];
        return changeable.every((entry) => entry.row[column.field] === first) ? first : 'unset';
    }

    protected toggleColumn(column: FileAccessColumn): void {
        if (this.readonly()) return;
        this.setEverywhere([column], nextState(this.columnState(column), this.states()));
    }

    protected clearAll(): void {
        if (this.readonly()) return;
        this.setEverywhere(COLUMNS, 'unset');
    }

    protected allowAll(): void {
        if (this.readonly()) return;
        this.setEverywhere(COLUMNS, 'allow');
    }

    /** Removes the row, after the reader confirms what `removalQuestion` asks. */
    protected removeRow(entry: ListedRow, event: MouseEvent): void {
        event.stopPropagation();
        if (this.readonly() || !this.isRemovable(entry)) return;
        this.confirmThen(this.removalQuestion(entry, this.othersThan(entry)), () => this.dropRow(entry));
    }

    /** "Reset <item> to <folder>" for a row inside a folder, else "Remove <item>". */
    protected removeLabel(entry: ListedRow): string {
        const reset = this.resetOf(entry, this.othersThan(entry));
        if (!reset) return `Remove ${entry.name}`;
        return reset.folderPath ? `Reset ${entry.name} to ${reset.folderPath}` : `Reset ${entry.name}`;
    }

    /** Why the reader can't remove the row: it holds a deny they could not clear (clearing it gives); null when none. */
    protected removalRefusal(entry: ListedRow): string | null {
        if (entry.hidden) return null;
        const column = COLUMNS.find(
            (candidate) =>
                hasCell(entry, candidate) && entry.row[candidate.field] === 'deny' && !this.mayAllow(entry, candidate)
        );
        return column ? `Clearing its ${column.label} deny needs your ${this.missingLabels(entry, column)}` : null;
    }

    protected onRemoveAll(event: MouseEvent): void {
        event.stopPropagation();
        if (this.readonly()) return;
        this.removeAll.emit(
            this.listedRows()
                .filter((entry) => !this.isRemovable(entry))
                .map((entry) => entry.row)
        );
    }

    protected toggleFolder(path: string, event: MouseEvent): void {
        event.stopPropagation();
        this.collapsedFolderPaths.update((paths) => {
            const next = new Set(paths);
            if (!next.delete(path)) next.add(path);
            return next;
        });
    }

    /** What the cell says: the file, the column, the state, and why it is frozen or what giving needs. */
    protected cellLabel(entry: ListedRow, column: FileAccessColumn): string {
        const state = entry.row[column.field];
        const label = `${entry.name}, ${column.label}: ${state}`;
        const frozenReason = this.frozenReason(entry, column);
        if (frozenReason) return `${label}. ${frozenReason}`;
        const missing = this.missingActions(entry, column);
        if (entry.hidden || !missing.length) return label;
        const giving = state === 'deny' ? 'Clearing' : 'Allowing';
        return `${label}. ${giving} it needs your ${this.missingLabels(entry, column)}`;
    }

    /** The state a folder without its own row takes from the folder row deciding it; null when none shows. */
    protected inheritedState(row: DisplayRow, column: FileAccessColumn): FileAccessState | null {
        return row.kind === 'folder' && row.decider?.kind === 'row' ? row.decider.access[column.field] : null;
    }

    /** List exists only on folders: a file shows "–" in its place. A hidden row's type is unknown: it keeps the cell. */
    protected hasCell(entry: ListedRow, column: FileAccessColumn): boolean {
        return hasCell(entry, column);
    }

    protected columnLabel(column: FileAccessColumn): string {
        return `${column.label} for all files: ${this.columnState(column)}`;
    }

    /** The reader lacks the action and the cell has nothing narrower to take: clicking it does nothing. */
    protected isInert(entry: ListedRow, column: FileAccessColumn): boolean {
        return !this.mayAllow(entry, column) && narrowedState(entry.row[column.field], this.states()) === null;
    }

    /** Greyed where the reader can't give: ticking the cell, or clearing its deny. An allow can always be taken away. */
    protected isGreyed(entry: ListedRow, column: FileAccessColumn): boolean {
        return !entry.hidden && !this.mayAllow(entry, column) && entry.row[column.field] !== 'allow';
    }

    /** Why the cell is frozen; null when it is not. A hidden row is locked as a whole instead. */
    protected frozenReason(entry: ListedRow, column: FileAccessColumn): string | null {
        if (entry.hidden) return null;
        return this.frozenCellReason()?.(entry.row, column.action) ?? null;
    }

    /** The hover text of the cell's wrapper: why it is frozen, else the host's hint, else what a folder's cell gives. */
    protected cellWrapperTooltip(entry: ListedRow, column: FileAccessColumn): string | null {
        if (entry.hidden) return null;
        return (
            this.frozenReason(entry, column) ??
            this.cellHint()?.(entry.row, column.action) ??
            (entry.type === 'folder' ? (FOLDER_CELL_HINTS[column.action] ?? null) : null)
        );
    }

    /**
     * A row is removable unless its file is hidden, removing it would clear a frozen cell, or it holds a deny the
     * reader could not clear.
     */
    protected isRemovable(entry: ListedRow): boolean {
        if (entry.hidden || this.removalRefusal(entry)) return false;
        return !COLUMNS.some((column) => entry.row[column.field] !== 'unset' && this.frozenReason(entry, column));
    }

    protected displayRowKey(row: DisplayRow): string {
        const entry = row.entry;
        if (!entry) return row.kind === 'folder' ? `folder-path:${row.path}` : '';
        return entry.hidden ? `hidden:${entry.index}` : `${row.kind}:${entry.row.storage_file}`;
    }

    /** The cell exists and is neither on a hidden row nor frozen; the list itself may still be read-only. */
    private isEditable(entry: ListedRow, column: FileAccessColumn): boolean {
        return !entry.hidden && hasCell(entry, column) && !this.frozenReason(entry, column);
    }

    /** The bulk controls change only cells the reader holds: they never take away or give what the reader lacks. */
    private isBulkChangeable(entry: ListedRow, column: FileAccessColumn): boolean {
        return this.isEditable(entry, column) && this.mayAllow(entry, column);
    }

    private mayAllow(entry: ListedRow, column: FileAccessColumn): boolean {
        return this.missingActions(entry, column).length === 0;
    }

    private missingActions(entry: ListedRow, column: FileAccessColumn): ActionCode[] {
        return missingReaderActions(column.action, entry.type, entry.actions);
    }

    /** "<the reader's missing actions> on this <file | folder>", in the catalog's words. */
    private missingLabels(entry: ListedRow, column: FileAccessColumn): string {
        const labels = this.actionLabels();
        const missing = this.missingActions(entry, column).map((action) => labels.get(action) ?? action);
        return `${joinLabels(missing)} on this ${entry.type}`;
    }

    /**
     * The question before the row is removed, with `remaining` the rows left afterwards; null when none is needed.
     * Inside a folder: the host's reset question, when the reset changes what the item is allowed or denied. With no
     * folder row deciding the item afterwards: the reader confirms dropping allows they could not give back.
     */
    private removalQuestion(entry: ListedRow, remaining: readonly PlacedRow[]): RemovalQuestion | null {
        const reset = this.resetOf(entry, remaining);
        if (reset) {
            const question = this.resetQuestion();
            return question && changesAccess(reset) ? { kind: 'reset', dialog: question(reset) } : null;
        }
        const lacked = COLUMNS.filter(
            (column) => hasCell(entry, column) && entry.row[column.field] === 'allow' && !this.mayAllow(entry, column)
        );
        return lacked.length ? { kind: 'remove', dialog: rowRemovalQuestion(entry, lacked) } : null;
    }

    /** Every row but `entry`. */
    private othersThan(entry: ListedRow): ListedRow[] {
        return this.listedRows().filter((other) => other.index !== entry.index);
    }

    /**
     * What removing the row changes for its item, with `remaining` the rows left afterwards; null when no folder row
     * decides the item afterwards.
     */
    private resetOf(entry: ListedRow, remaining: readonly PlacedRow[]): MachineFileAccessReset | null {
        if (entry.hidden || !entry.path) return null;
        const path = entry.type === 'folder' ? asFolderPath(entry.path) : entry.path;
        const decider = deciderOf(path, remaining, this.pathsDecidedByHiddenRows());
        if (!decider) return null;
        const itemName = entry.type === 'folder' ? asFolderPath(entry.name) : entry.name;
        if (decider.kind === 'hidden-row') return { itemName, folderPath: null, gained: [], lost: [], cleared: [] };
        const columns = COLUMNS.filter((column) => hasCell(entry, column));
        const labelsWhere = (test: (own: FileAccessState, folder: FileAccessState) => boolean): string[] =>
            columns
                .filter((column) => test(entry.row[column.field], decider.access[column.field]))
                .map((column) => column.label);
        return {
            itemName,
            folderPath: decider.folderPath,
            gained: labelsWhere((own, folder) => folder === 'allow' && own !== 'allow'),
            lost: labelsWhere((own, folder) => own === 'allow' && folder !== 'allow'),
            cleared: labelsWhere((own, folder) => own === 'deny' && folder !== 'deny'),
        };
    }

    /** Runs `confirmed` at once without a question, else once the reader confirms it; `cancelled` when they don't. */
    private confirmThen(question: RemovalQuestion | null, confirmed: () => void, cancelled?: () => void): void {
        if (!question) {
            confirmed();
            return;
        }
        this.confirmation
            .confirm(question.dialog)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => (result === true ? confirmed() : cancelled?.()));
    }

    /** Drops the row by file, not position: a confirmation may answer after the rows changed. */
    private dropRow(entry: ListedRow): void {
        this.rowsChange.emit(this.rows().filter((row) => row.storage_file !== entry.row.storage_file));
    }

    /**
     * The rows of `ids`, new to the list: each a copy of the folder row deciding it among `placed` (with the rows
     * added before it, outer folders first), and the folder each was copied from; closed when none decides it, or a
     * hidden row does.
     */
    private addedRows(
        ids: readonly number[],
        placed: PlacedRow[]
    ): { added: Map<number, MachineFileAccessRow>; copiedFrom: Map<number, string> } {
        const { known } = this.storageIndex();
        const hiddenDecided = this.pathsDecidedByHiddenRows();
        const copiedFrom = new Map(this.copiedFromPaths());
        const added = new Map<number, MachineFileAccessRow>();
        const depth = (id: number): number => known.get(id)?.path.length ?? 0;
        for (const id of [...ids].sort((left, right) => depth(left) - depth(right))) {
            const item = known.get(id);
            const type = item?.type ?? 'file';
            const decider = item ? deciderOf(item.path, placed, hiddenDecided) : null;
            const row = copiedRow(id, type, decider?.kind === 'row' ? decider.access : null);
            added.set(id, row);
            if (decider?.kind === 'row') copiedFrom.set(id, decider.folderPath);
            else copiedFrom.delete(id);
            if (item) placed.push({ path: item.path, type, hidden: false, row });
        }
        return { added, copiedFrom };
    }

    private setCell(entry: ListedRow, column: FileAccessColumn, state: FileAccessState): void {
        // By file, not position: a confirmation may answer after the rows changed.
        this.emitRows((row) => (row.storage_file === entry.row.storage_file ? { ...row, [column.field]: state } : row));
    }

    /** Sets the columns of every cell the bulk controls may change. */
    private setEverywhere(columns: readonly FileAccessColumn[], state: FileAccessState): void {
        const entries = this.listedRows();
        this.emitRows((row, index) => {
            const entry = entries[index];
            const changed = { ...row };
            for (const column of columns) {
                if (this.isBulkChangeable(entry, column)) changed[column.field] = state;
            }
            return changed;
        });
    }

    private emitRows(change: (row: MachineFileAccessRow, index: number) => MachineFileAccessRow): void {
        this.rowsChange.emit(this.rows().map(change));
    }
}

/**
 * The row of a newly added item: a copy of `source`, the folder row deciding it, so adding it changes nothing (List
 * only on a folder); closed when there is none.
 */
function copiedRow(
    storageFile: number,
    type: 'file' | 'folder',
    source: MachineFileAccessRow | null
): MachineFileAccessRow {
    const row: MachineFileAccessRow = {
        storage_file: storageFile,
        can_list: 'unset',
        can_view: 'unset',
        can_edit: 'unset',
        can_delete: 'unset',
    };
    for (const column of COLUMNS) {
        if (source && fileAccessActionApplies(column.action, type === 'folder'))
            row[column.field] = source[column.field];
    }
    return row;
}

/**
 * What decides the item at `path` (a folder's ending in "/") without its own row: the nearest visible folder row
 * above it, unless the host says a row the reader can't see is nearer; null when nothing does.
 */
function deciderOf(path: string, rows: readonly PlacedRow[], hiddenDecidedPaths: readonly string[]): Decider | null {
    const folderRows = rows.flatMap((candidate) => {
        if (candidate.hidden || candidate.type !== 'folder' || !candidate.path) return [];
        const folderPath = asFolderPath(candidate.path);
        return folderPath === path ? [] : [{ path: folderPath, row: candidate.row }];
    });
    const nearest = decidingRow(path, folderRows);
    const nearestLength = nearest?.path.length ?? 0;
    // The hidden row deciding `hiddenPath` sits at or above it: it is nearer than any visible row above that path.
    const hiddenRowDecides = hiddenDecidedPaths.some(
        (hiddenPath) => coversPath(hiddenPath, path) && hiddenPath.length >= nearestLength
    );
    if (hiddenRowDecides) return { kind: 'hidden-row' };
    return nearest ? { kind: 'row', folderPath: nearest.path, access: nearest.row } : null;
}

/**
 * A reset changes what the item is allowed or denied, or can't be told as it is decided by a row the reader can't
 * see.
 */
function changesAccess(reset: MachineFileAccessReset): boolean {
    return reset.folderPath === null || [reset.gained, reset.lost, reset.cleared].some((labels) => labels.length > 0);
}

/** One question for several removals: each one's own question in turn; a single one is asked as it is. */
function combinedQuestion(questions: readonly RemovalQuestion[]): RemovalQuestion | null {
    if (questions.length < 2) return questions[0] ?? null;
    const kind = questions.every((question) => question.kind === 'reset') ? 'reset' : 'remove';
    return {
        kind,
        dialog: {
            title: kind === 'reset' ? 'Reset these files and folders?' : 'Remove these files and folders?',
            message: questions.map(({ dialog }) => `${escapeHtml(dialog.title)} ${dialog.message}`).join('<br>'),
            confirmText: kind === 'reset' ? 'Reset' : 'Remove',
            cancelText: 'Cancel',
            type: 'warning',
        },
    };
}

/**
 * Paths (ending in "/") of the folder rows with a row the reader can see anywhere inside whose allow or deny differs
 * from the folder row's, on the permissions that inner item has (a file has no List). Hidden rows never count.
 */
function foldersWithDifferingItems(rows: readonly ListedRow[]): ReadonlySet<string> {
    const visible = rows.filter((entry) => !entry.hidden && entry.path);
    const differing = new Set<string>();
    for (const folder of visible) {
        if (folder.type !== 'folder') continue;
        const folderPath = asFolderPath(folder.path);
        const itemsDiffer = visible.some(
            (inner) =>
                inner !== folder &&
                coversPath(folderPath, inner.path) &&
                COLUMNS.some((column) => hasCell(inner, column) && inner.row[column.field] !== folder.row[column.field])
        );
        if (itemsDiffer) differing.add(folderPath);
    }
    return differing;
}

function deciderNote(decider: Decider): string {
    return decider.kind === 'row' ? `from ${decider.folderPath}` : HIDDEN_DECIDER_NOTE;
}

/** List exists only on folders. A hidden row's type is unknown: it keeps every cell. */
function hasCell(entry: ListedRow, column: FileAccessColumn): boolean {
    return entry.hidden || fileAccessActionApplies(column.action, entry.type === 'folder');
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
    return readerActionsToAllow(action, type).filter((needed) => !heldSet.has(needed));
}

/** The next state of a cell the reader holds. `allow-deny`: unset → allow → deny → unset. `allow-only`: unset ↔ allow. */
function nextState(current: FileAccessState, states: 'allow-deny' | 'allow-only'): FileAccessState {
    if (states === 'allow-only') return current === 'unset' ? 'allow' : 'unset';
    if (current === 'unset') return 'allow';
    if (current === 'allow') return 'deny';
    return 'unset';
}

/**
 * The next state of a cell the reader lacks the action for: only a narrower one (allow → unset; unset → deny where
 * deny exists); null when there is none, as clearing a deny would give.
 */
function narrowedState(current: FileAccessState, states: 'allow-deny' | 'allow-only'): FileAccessState | null {
    if (current === 'allow') return 'unset';
    if (current === 'unset' && states === 'allow-deny') return 'deny';
    return null;
}

/** The question before removing a row whose `lacked` allows the reader could not give back. */
function rowRemovalQuestion(entry: ListedRow, lacked: readonly FileAccessColumn[]): ConfirmationDialogData {
    const actions = joinLabels(lacked.map((column) => column.label));
    return {
        title: `Remove ${actions} on ${entry.path || entry.name}?`,
        message: `You don't hold ${actions} there, so you won't be able to give it back.`,
        confirmText: 'Remove',
        cancelText: 'Cancel',
        type: 'warning',
    };
}

/** The question before narrowing a cell the reader could not give back. */
function narrowingQuestion(
    entry: ListedRow,
    column: FileAccessColumn,
    narrowed: FileAccessState
): ConfirmationDialogData {
    const path = entry.path || entry.name;
    const deny = narrowed === 'deny';
    return {
        title: deny ? `Deny ${column.label} on ${path}?` : `Remove ${column.label} on ${path}?`,
        message: deny
            ? `You don't hold ${column.label} there, so you won't be able to clear this deny.`
            : `You don't hold ${column.label} there, so you won't be able to give it back.`,
        confirmText: deny ? 'Deny' : 'Remove',
        cancelText: 'Cancel',
        type: 'warning',
    };
}

/**
 * The reader's actions that let them give an allow of `action` on an item of `type`: list / view → View; edit → Edit,
 * and Create on a folder; delete → Delete.
 */
export function readerActionsToAllow(action: FileAccessAction, type: 'file' | 'folder'): ActionCode[] {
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

function asFolderPath(path: string): string {
    return `${trimSlash(path)}/`;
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
                if (node.entry) out.push({ kind: 'file', entry: node.entry, depth, notes: [] });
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
                notes: [],
            });
            if (expanded) flatten(node.children, depth + 1);
        }
    };
    flatten(root, 0);
    for (const entry of entries) {
        if (entry.hidden) out.push({ kind: 'file', entry, depth: 0, notes: [] });
    }
    return out;
}

function compareNodes(left: TreeNode, right: TreeNode): number {
    if (left.type !== right.type) return left.type === 'folder' ? -1 : 1;
    return left.name.localeCompare(right.name, undefined, { sensitivity: 'base' });
}
