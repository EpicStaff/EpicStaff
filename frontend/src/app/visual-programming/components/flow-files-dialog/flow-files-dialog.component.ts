import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { CdkConnectedOverlay, CdkOverlayOrigin, ConnectedPosition } from '@angular/cdk/overlay';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    MachineFileAccessListComponent,
    MachineFileAccessRow,
    MachineFileTreeNode,
    missingReaderActions,
} from '@shared/components';
import { FileAccessAction, NodeType } from '@shared/models';
import { escapeHtml } from '@shared/utils';
import { map, Observable, of, switchMap, take } from 'rxjs';

import {
    CreateFolderDialogComponent,
    CreateFolderDialogResult,
} from '../../../features/files/components/create-folder-dialog/create-folder-dialog.component';
import { StorageApiService } from '../../../features/files/services/storage-api.service';
import { givenByFlowFiles } from '../../core/helpers/flow-file-cover.util';
import { picksStorageFile } from '../../core/helpers/node-storage-access.util';
import {
    FLOW_FILE_ACTION_LABEL,
    FLOW_FILE_ACTIONS,
    FlowFileAction,
    FlowFilePermission,
    toFileAccessAction,
    toFlowFileAction,
} from '../../core/models/flow-files.model';
import { FlowStorageAccessSummaryNodeReference } from '../../core/models/flow-storage-access-summary.model';
import { NodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NodeSaveErrorsStore } from '../../services/node-save-errors.store';
import { storageFilePermissionsKey } from '../../utils/save/payload';

type ItemType = 'file' | 'folder';

/** What the storage tree tells of a file or folder. */
interface StorageItemFacts {
    path: string;
    type: ItemType;
    actions?: MachineFileTreeNode['entity_actions_allowed'];
}

/** A row of the flow and the matrix row shown for it. */
interface ListedFlowFile {
    source: FlowFilePermission;
    matrixRow: MachineFileAccessRow;
}

/** A file or folder agents ask for that the flow gives nothing on. */
interface NotGivenRequest {
    storageFileId: number;
    path: string;
    nodeNames: string[];
}

/** The reader's action a cell of the matrix needs: List and View both need View. */
const READER_ACTION_LABEL: Readonly<Record<FileAccessAction, string>> = {
    list: 'View',
    view: 'View',
    edit: 'Edit',
    delete: 'Delete',
};

/** The list of nodes opens under the "Used by" button, or above it near the bottom of the screen. */
const USAGE_POSITIONS: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
];

const FOLDER_EDIT_HINT =
    'Change files in this folder and add new ones. To tick it you need Edit and Create on the folder.';

const AGENT_AND_TASK_TYPES: ReadonlySet<NodeType> = new Set([NodeType.AGENT, NodeType.TASK]);

/** The id of the dialog's title, which names the dialog (`ariaLabelledBy`). Only one Flow files dialog is open at a time. */
export const FLOW_FILES_DIALOG_TITLE_ID = 'flow-files-dialog-title';

/**
 * The flow's Flow files: the files and folders its nodes may use, each with List / View / Edit / Delete. Edits change
 * the unsaved flow (one undo step each); the flow page saves them. A cell the reader does not hold is frozen; widening
 * or removing a row that nodes use asks first and names the nodes. At the bottom, read-only: what agents ask for that
 * the flow gives nothing on.
 */
@Component({
    selector: 'app-flow-files-dialog',
    imports: [AppSvgIconComponent, CdkConnectedOverlay, CdkOverlayOrigin, MachineFileAccessListComponent, MatTooltip],
    templateUrl: './flow-files-dialog.component.html',
    styleUrl: './flow-files-dialog.component.scss',
})
export class FlowFilesDialogComponent {
    private readonly storageTree = signal<readonly MachineFileTreeNode[]>([]);
    private readonly storageTreeState = signal<'loading' | 'loaded' | 'failed'>('loading');
    /** The row whose list of nodes is open. */
    private readonly openUsageStorageFileId = signal<number | null>(null);

    private readonly flowService = inject(FlowService);
    private readonly fileAccess = inject(FlowFileAccessStore);

    private readonly storageItemById = computed(() => indexStorageTree(this.storageTree()));

    private readonly listedRows = computed<ListedFlowFile[]>(() =>
        this.flowService.storageFilePermissions().map((source) => ({ source, matrixRow: toMatrixRow(source) }))
    );

    protected readonly matrixRows = computed(() => this.listedRows().map((listed) => listed.matrixRow));

    /** The names of the nodes using each visible row of the unsaved flow. */
    private readonly usersByStorageFileId = computed(
        () =>
            new Map(
                this.flowService
                    .storageFilePermissions()
                    .flatMap((row): [number, string[]][] =>
                        row.storage_file === null ? [] : [[row.storage_file, this.usersOf(row.storage_file)]]
                    )
            )
    );

    /**
     * What the agent and task nodes still on the canvas ask for (as of the last save) that the visible rows give nothing
     * on. A hidden row gives nothing here: the reader can't tell what it covers.
     */
    protected readonly notGivenRequests = computed<NotGivenRequest[]>(() => {
        const flowFiles = this.flowService
            .storageFilePermissions()
            .filter((row) => row.storage_file !== null)
            .map((row) => ({ path: this.pathOf(row), actions: row.actions }));
        const byStorageFileId = new Map<number, NotGivenRequest & { actions: Set<FlowFileAction> }>();
        for (const summaryNode of this.fileAccess.nodes()) {
            const node = this.canvasNodeOf(summaryNode);
            if (!node) continue;
            for (const request of summaryNode.surface_file_requests) {
                let entry = byStorageFileId.get(request.storage_file);
                if (!entry) {
                    entry = {
                        storageFileId: request.storage_file,
                        path: request.reference_names.storage_file,
                        nodeNames: [],
                        actions: new Set(),
                    };
                    byStorageFileId.set(request.storage_file, entry);
                }
                request.requested_actions.forEach((action) => entry.actions.add(action));
                if (!entry.nodeNames.includes(node.node_name)) entry.nodeNames.push(node.node_name);
            }
        }
        return [...byStorageFileId.values()]
            .filter(
                (entry) => givenByFlowFiles({ path: entry.path, actions: [...entry.actions] }, flowFiles).length === 0
            )
            .map(({ storageFileId, path, nodeNames }) => ({ storageFileId, path, nodeNames }));
    });

    private readonly flowReadOnly = inject(FlowReadOnlyService);
    private readonly saveErrors = inject(NodeSaveErrorsStore);

    /**
     * Read-only in a read-only flow, and while what decides the frozen cells is still loading: the storage tree (rows
     * added here) or the first summary of the flow (saved rows), so no cell shows free before it is known.
     */
    protected readonly readonly = computed(
        () =>
            this.flowReadOnly.isReadOnly() ||
            this.storageTreeState() === 'loading' ||
            (this.fileAccess.isLoading() && !this.fileAccess.isLoaded())
    );

    protected readonly dialogRef = inject(DialogRef);
    protected readonly refusal = this.saveErrors.flowRefusal;
    protected readonly fileTree = this.storageTree.asReadonly();
    protected readonly usagePositions = USAGE_POSITIONS;
    protected readonly titleId = FLOW_FILES_DIALOG_TITLE_ID;
    /** For the matrix: why the reader may not change a cell, or null. */
    protected readonly frozenCellReason = (row: MachineFileAccessRow, action: FileAccessAction): string | null =>
        row.storage_file === null ? null : this.frozenReason(row.storage_file, action);

    /** For the matrix: what the Edit cell of a folder gives and needs. */
    protected readonly cellHint = (row: MachineFileAccessRow, action: FileAccessAction): string | null =>
        action === 'edit' && row.storage_file !== null && this.typeOf(row.storage_file) === 'folder'
            ? FOLDER_EDIT_HINT
            : null;

    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly storageApi = inject(StorageApiService);
    private readonly dialog = inject(Dialog);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.loadStorageTree();
        // Without the summary every saved row's cells are frozen as if the reader lacked the action.
        this.fileAccess.reloadIfMissing();
    }

    protected onRowsChange(matrixRows: MachineFileAccessRow[]): void {
        if (this.readonly()) return;
        const before = this.flowService.storageFilePermissions();
        const rowIdsBefore = new Set(before.map((row) => row.storage_file));
        // Rows of hidden files go back exactly as read: the matrix never changes them, but may hand back copies.
        const after = [
            ...matrixRows.flatMap((row) =>
                row.storage_file === null ? [] : [this.toFlowFilePermission(row, rowIdsBefore)]
            ),
            ...before.filter((row) => row.storage_file === null),
        ];
        if (storageFilePermissionsKey(after) === storageFilePermissionsKey(before)) return;
        this.confirmEach(this.confirmationsFor(before, after))
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((confirmed) => {
                // The rows may have changed while the confirmation was open (an undo); the answer was about `before`.
                if (confirmed && this.flowService.storageFilePermissions() === before) {
                    // The refusal was about rows the person has now changed.
                    this.saveErrors.setFlowRefusal(null);
                    this.flowService.setStorageFilePermissions(after);
                }
            });
    }

    /** "Remove all files": every row the reader may remove, which leaves hidden rows and rows with a frozen action. */
    protected onRemoveAll(): void {
        if (this.readonly()) return;
        this.onRowsChange(
            this.listedRows()
                .filter(({ source }) => !this.isRemovable(source))
                .map((listed) => listed.matrixRow)
        );
    }

    protected openAddFiles(): void {
        if (this.readonly()) return;
        this.dialog
            .open<CreateFolderDialogResult>(CreateFolderDialogComponent)
            .closed.pipe(take(1), takeUntilDestroyed(this.destroyRef))
            .subscribe((result) => {
                if (result?.type === 'upload') this.loadStorageTree();
            });
    }

    protected usersOfRow(row: MachineFileAccessRow): readonly string[] {
        return row.storage_file === null ? [] : (this.usersByStorageFileId().get(row.storage_file) ?? []);
    }

    protected usageLabel(count: number): string {
        return `Used by ${count} ${count === 1 ? 'node' : 'nodes'}`;
    }

    protected isUsageOpen(row: MachineFileAccessRow): boolean {
        return row.storage_file !== null && this.openUsageStorageFileId() === row.storage_file;
    }

    protected toggleUsage(row: MachineFileAccessRow, event: MouseEvent): void {
        // The detail sits in the folder's name cell, whose click folds the folder.
        event.stopPropagation();
        this.openUsageStorageFileId.update((open) => (open === row.storage_file ? null : row.storage_file));
    }

    protected closeUsage(): void {
        this.openUsageStorageFileId.set(null);
    }

    private loadStorageTree(): void {
        this.storageApi
            .tree()
            .pipe(
                map((response): readonly MachineFileTreeNode[] => response.tree.children ?? []),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (nodes) => {
                    this.storageTree.set(nodes);
                    this.storageTreeState.set('loaded');
                },
                // Rows still show by name; rows added here then have every cell frozen (nothing is known of them).
                error: () => this.storageTreeState.set('failed'),
            });
    }

    /**
     * Why the reader may not tick or untick `action` on the row of `storageFileId`: what the summary says they hold on a
     * saved row; on a row added since, what the storage tree says (the matrix starts a new row from the same rule).
     */
    private frozenReason(storageFileId: number, action: FileAccessAction): string | null {
        if (this.readerHolds(storageFileId, action)) return null;
        const missing = READER_ACTION_LABEL[action];
        return this.typeOf(storageFileId) === 'folder'
            ? `Your role lacks ${missing} on this folder or on something inside it.`
            : `Your role lacks ${missing} on this file.`;
    }

    /**
     * Whether the reader may tick or untick `action` on the row of `storageFileId`; false when it is not known. A saved
     * row: what the summary says (a folder: on everything inside it); without a summary, unknown. A row added since the
     * last save: the tree item's actions, as the matrix judges them.
     */
    private readerHolds(storageFileId: number, action: FileAccessAction): boolean {
        if (!this.fileAccess.isLoaded()) return false;
        const held = this.fileAccess.heldActions(storageFileId);
        if (held) return held.includes(toFlowFileAction(action));
        const item = this.storageItemById().get(storageFileId);
        return item !== undefined && missingReaderActions(action, item.type, item.actions).length === 0;
    }

    /** As the matrix judges it: not a hidden row, and no ticked action is frozen. */
    private isRemovable(row: FlowFilePermission): boolean {
        const storageFileId = row.storage_file;
        if (storageFileId === null) return false;
        return !row.actions.some((action) => this.frozenReason(storageFileId, toFileAccessAction(action)));
    }

    /**
     * The nodes that use the row of `storageFileId`, each named once: the code, File Extractor and Audio nodes of the
     * unsaved flow that pick it, then the agent and task nodes the summary says it reaches, still on the canvas.
     */
    private usersOf(storageFileId: number): string[] {
        const pickers = this.flowService.nodes().filter((node) => picksStorageFile(node, storageFileId));
        const agentsAndTasks = this.fileAccess.nodesUsing(storageFileId).flatMap((reference) => {
            const node = this.canvasNodeOf(reference);
            return node ? [node] : [];
        });
        return [...new Set<NodeModel>([...pickers, ...agentsAndTasks])].map((node) => node.node_name);
    }

    /** The agent or task node on the canvas that the summary's `reference` is; undefined when it is no longer there. */
    private canvasNodeOf(reference: FlowStorageAccessSummaryNodeReference): NodeModel | undefined {
        return this.flowService
            .nodes()
            .find(
                (candidate) =>
                    AGENT_AND_TASK_TYPES.has(candidate.type) &&
                    candidate.backendId != null &&
                    this.fileAccess.isSummaryNodeOf(reference, candidate.type, candidate.backendId)
            );
    }

    /** One confirmation per row that nodes use and the change removes or gives more actions on. */
    private confirmationsFor(
        before: readonly FlowFilePermission[],
        after: readonly FlowFilePermission[]
    ): ConfirmationDialogData[] {
        const afterById = new Map(after.flatMap((row) => (row.storage_file === null ? [] : [[row.storage_file, row]])));
        const asks: ConfirmationDialogData[] = [];
        for (const row of before) {
            if (row.storage_file === null) continue;
            const users = this.usersByStorageFileId().get(row.storage_file) ?? [];
            if (users.length === 0) continue;
            const path = escapeHtml(this.pathOf(row));
            const names = escapeHtml(users.join(', '));
            const changed = afterById.get(row.storage_file);
            if (!changed) {
                asks.push({
                    title: `Remove "${this.pathOf(row)}" from this flow?`,
                    message: `These nodes lose access to it: ${names}.`,
                    confirmText: 'Remove',
                    cancelText: 'Cancel',
                    type: 'danger',
                });
                continue;
            }
            const gained = FLOW_FILE_ACTIONS.filter(
                (action) => changed.actions.includes(action) && !row.actions.includes(action)
            );
            if (gained.length === 0) continue;
            asks.push({
                title: `Give more access to ${users.length} ${users.length === 1 ? 'node' : 'nodes'}?`,
                message: `These nodes use "${path}" and will get ${gained.map((action) => FLOW_FILE_ACTION_LABEL[action]).join(', ')} on it: ${names}.`,
                confirmText: 'Give access',
                cancelText: 'Cancel',
                type: 'warning',
            });
        }
        return asks;
    }

    /** True once every confirmation is confirmed, one after another; false at the first that is not. */
    private confirmEach(asks: readonly ConfirmationDialogData[]): Observable<boolean> {
        return asks.reduce<Observable<boolean>>(
            (previous, ask) =>
                previous.pipe(
                    switchMap((confirmed) =>
                        confirmed ? this.confirmation.confirm(ask).pipe(map((result) => result === true)) : of(false)
                    )
                ),
            of(true)
        );
    }

    /**
     * The flow's row of a visible matrix row: the one shown when the matrix left it as it was. A row new to the flow
     * (its file is not in `rowIdsBefore`, the rows before the change) starts only with actions the reader holds by
     * `readerHolds`, the same rule that freezes its cells, so it never starts with a ticked frozen cell.
     */
    private toFlowFilePermission(
        matrixRow: MachineFileAccessRow,
        rowIdsBefore: ReadonlySet<number | null>
    ): FlowFilePermission {
        const listed = this.listedRows().find((candidate) => candidate.matrixRow === matrixRow);
        if (listed) return listed.source;
        const storageFileId = matrixRow.storage_file as number;
        const ticked = FLOW_FILE_ACTIONS.filter((action) => matrixRow[matrixField(action)] === 'allow');
        const actions = rowIdsBefore.has(storageFileId)
            ? ticked
            : ticked.filter((action) => this.readerHolds(storageFileId, toFileAccessAction(action)));
        const existing = this.flowService.storageFilePermissions().find((row) => row.storage_file === storageFileId);
        const path = this.storageItemById().get(storageFileId)?.path;
        const referenceNames = existing?.reference_names ?? (path ? { storage_file: path } : undefined);
        return { storage_file: storageFileId, actions, ...(referenceNames ? { reference_names: referenceNames } : {}) };
    }

    private pathOf(row: FlowFilePermission): string {
        const item = row.storage_file === null ? undefined : this.storageItemById().get(row.storage_file);
        return item?.path ?? row.reference_names?.storage_file ?? '';
    }

    private typeOf(storageFileId: number): ItemType {
        const item = this.storageItemById().get(storageFileId);
        if (item) return item.type;
        const row = this.flowService
            .storageFilePermissions()
            .find((candidate) => candidate.storage_file === storageFileId);
        return row?.reference_names?.storage_file?.endsWith('/') ? 'folder' : 'file';
    }
}

function matrixField(action: FlowFileAction): `can_${FileAccessAction}` {
    return `can_${toFileAccessAction(action)}`;
}

function toMatrixRow(row: FlowFilePermission): MachineFileAccessRow {
    const state = (action: FlowFileAction) => (row.actions.includes(action) ? 'allow' : 'unset');
    return {
        storage_file: row.storage_file,
        can_list: state('list'),
        can_view: state('read'),
        can_edit: state('update'),
        can_delete: state('delete'),
        reference_names: row.reference_names,
    };
}

function indexStorageTree(nodes: readonly MachineFileTreeNode[]): Map<number, StorageItemFacts> {
    const byId = new Map<number, StorageItemFacts>();
    const visit = (node: MachineFileTreeNode): void => {
        if (node.id !== null)
            byId.set(node.id, { path: node.path, type: node.type, actions: node.entity_actions_allowed });
        node.children?.forEach(visit);
    };
    nodes.forEach(visit);
    return byId;
}
