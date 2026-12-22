import { Dialog, DialogRef } from '@angular/cdk/dialog';
import { CdkConnectedOverlay, CdkOverlayOrigin, ConnectedPosition } from '@angular/cdk/overlay';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    MachineFileAccessListComponent,
    MachineFileAccessRow,
    MachineFileTreeNode,
} from '@shared/components';
import { ActionCode, FileAccessAction, NodeType } from '@shared/models';
import { escapeHtml } from '@shared/utils';
import { map, Observable, of, switchMap, take } from 'rxjs';

import {
    CreateFolderDialogComponent,
    CreateFolderDialogResult,
} from '../../../features/files/components/create-folder-dialog/create-folder-dialog.component';
import { StorageApiService } from '../../../features/files/services/storage-api.service';
import { decidingRow, givenByFlowFiles } from '../../core/helpers/flow-file-cover.util';
import { picksStorageFile } from '../../core/helpers/node-storage-access.util';
import {
    FLOW_FILE_ACTION_LABEL,
    FLOW_FILE_ACTIONS,
    FlowFileAction,
    FlowFilePermission,
    toFileAccessAction,
} from '../../core/models/flow-files.model';
import {
    FlowStorageAccessNoteKind,
    FlowStorageAccessSummaryNodeReference,
} from '../../core/models/flow-storage-access-summary.model';
import { NodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NodeSaveErrorsStore } from '../../services/node-save-errors.store';
import { storageFilePermissionsKey } from '../../utils/save/payload';
import {
    flowFilesRemovalQuestion,
    HIDDEN_CHANGES_SENTENCE,
    RemovedFlowFileRow,
} from './flow-files-removal-question.util';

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
    /** Rows or surfaces the reader can't see change what is given on it. */
    affectedByHidden: boolean;
}

/** A storage limit on a path, for a node still on the canvas. */
interface ShownAccessNote {
    nodeName: string;
    path: string;
    text: string;
    /** The agent page to link; null when there is none to link. */
    agentDefinitionId: number | null;
}

/**
 * The reader's actions that let them give each action of a row (as the matrix judges a cell): List and View need
 * View; Edit needs Edit, and Create on a folder; Delete needs Delete.
 */
const READER_ACTION_CODES: Readonly<Record<FlowFileAction, readonly ActionCode[]>> = {
    list: [ActionCode.Read],
    read: [ActionCode.Read],
    update: [ActionCode.Update, ActionCode.Create],
    delete: [ActionCode.Delete],
};

/** What storage does on a note's path, unlike what the rows say. */
const ACCESS_NOTE_TEXT: Readonly<Record<FlowStorageAccessNoteKind, string>> = {
    names_visible_in_listing: 'Closed for listing, yet its file names show when the folder above is listed.',
    closed_inside_open: "Allowed, yet storage can't open it: a folder above it is closed.",
};

const PREVIEW_FAILED_MESSAGE = "Couldn't check what removing it changes for the nodes, so it was kept. Try again.";

/** The list of nodes opens under the "Used by" button, or above it near the bottom of the screen. */
const USAGE_POSITIONS: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
];

const AGENT_AND_TASK_TYPES: ReadonlySet<NodeType> = new Set([NodeType.AGENT, NodeType.TASK]);

/** The id of the dialog's title, which names the dialog (`ariaLabelledBy`). Only one Flow files dialog is open at a time. */
export const FLOW_FILES_DIALOG_TITLE_ID = 'flow-files-dialog-title';

/**
 * The flow's Flow files: the files and folders its nodes may use, each with List / View / Edit / Delete. Edits change
 * the unsaved flow (one undo step each); the flow page saves them. Giving needs the reader's action (on a saved row's
 * folder: on everything inside it, as the summary says); taking away is free, confirmed when the reader could not give
 * it back. Widening a row that nodes use asks first and names the nodes. Removing rows asks the server what that
 * changes for each node (inside a folder it resets the item to the folder) and asks when something changes. On top,
 * the storage limits the summary tells of; at the bottom, read-only: what agents ask for that the flow gives nothing on.
 */
@Component({
    selector: 'app-flow-files-dialog',
    imports: [
        AppSvgIconComponent,
        CdkConnectedOverlay,
        CdkOverlayOrigin,
        MachineFileAccessListComponent,
        MatTooltip,
        RouterLink,
    ],
    templateUrl: './flow-files-dialog.component.html',
    styleUrl: './flow-files-dialog.component.scss',
})
export class FlowFilesDialogComponent {
    private readonly storageTree = signal<readonly MachineFileTreeNode[]>([]);
    private readonly storageTreeState = signal<'loading' | 'loaded' | 'failed'>('loading');
    /** The row whose list of nodes is open. */
    private readonly openUsageStorageFileId = signal<number | null>(null);
    /** Why the last removal was not made: the server could not tell what it changes. */
    private readonly previewFailure = signal<string | null>(null);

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
     * What the agent and task nodes still on the canvas ask for (as of the last save) that the visible rows of the
     * unsaved flow give nothing on, each item decided by its own row or the nearest folder row above it. A hidden row
     * gives nothing here (the reader can't tell what it covers); the summary tells when one changes what is given.
     */
    protected readonly notGivenRequests = computed<NotGivenRequest[]>(() => {
        const flowFiles = this.visibleFlowFiles();
        const byStorageFileId = new Map<number, NotGivenRequest & { actions: Set<FlowFileAction> }>();
        for (const summaryNode of this.fileAccess.nodes()) {
            const node = this.canvasNodeOf(summaryNode, AGENT_AND_TASK_TYPES);
            if (!node) continue;
            for (const request of summaryNode.surface_file_requests) {
                let entry = byStorageFileId.get(request.storage_file);
                if (!entry) {
                    entry = {
                        storageFileId: request.storage_file,
                        path: request.reference_names.storage_file,
                        nodeNames: [],
                        affectedByHidden: false,
                        actions: new Set(),
                    };
                    byStorageFileId.set(request.storage_file, entry);
                }
                request.requested_actions.forEach((action) => entry.actions.add(action));
                if (!entry.nodeNames.includes(node.node_name)) entry.nodeNames.push(node.node_name);
                entry.affectedByHidden ||= request.affected_by_hidden === true;
            }
        }
        return [...byStorageFileId.values()]
            .filter(
                (entry) => givenByFlowFiles({ path: entry.path, actions: [...entry.actions] }, flowFiles).length === 0
            )
            .map(({ storageFileId, path, nodeNames, affectedByHidden }) => ({
                storageFileId,
                path,
                nodeNames,
                affectedByHidden,
            }));
    });

    /** The storage limits the summary tells of (as of the last save), on nodes still on the canvas. */
    protected readonly accessNotes = computed<ShownAccessNote[]>(() =>
        this.fileAccess.accessNotes().flatMap((note) => {
            const node = this.canvasNodeOf(note);
            return node
                ? [
                      {
                          nodeName: node.node_name,
                          path: note.reference_names.storage_file,
                          text: ACCESS_NOTE_TEXT[note.kind],
                          agentDefinitionId: note.agent_definition_id,
                      },
                  ]
                : [];
        })
    );

    protected readonly accessNotesLabel = computed(() => {
        const count = this.accessNotes().length;
        return `${count} access ${count === 1 ? 'note' : 'notes'}`;
    });

    private readonly flowReadOnly = inject(FlowReadOnlyService);
    private readonly saveErrors = inject(NodeSaveErrorsStore);

    /**
     * Read-only in a read-only flow, and while what decides which cells the reader may tick is not known: the storage
     * tree (rows added here) is loading, or the summary of the flow (saved rows) is not held, so no cell shows free
     * before it is known.
     */
    protected readonly readonly = computed(
        () => this.flowReadOnly.isReadOnly() || this.storageTreeState() === 'loading' || !this.fileAccess.isLoaded()
    );

    /**
     * The storage tree as the matrix judges what the reader may give: on an item with a saved row, the actions the
     * summary says they hold there (a folder: on everything inside it); elsewhere, the tree's own.
     */
    protected readonly fileTree = computed(() => {
        const withHeldActions = (node: MachineFileTreeNode): MachineFileTreeNode => {
            const held = node.id === null ? null : this.fileAccess.heldActions(node.id);
            return {
                ...node,
                ...(held ? { entity_actions_allowed: readerActionCodes(held) } : {}),
                ...(node.children ? { children: node.children.map(withHeldActions) } : {}),
            };
        };
        return this.storageTree().map(withHeldActions);
    });

    protected readonly dialogRef = inject(DialogRef);
    protected readonly refusal = computed(() => this.previewFailure() ?? this.saveErrors.flowRefusal());
    protected readonly usagePositions = USAGE_POSITIONS;
    protected readonly titleId = FLOW_FILES_DIALOG_TITLE_ID;
    protected readonly hiddenChangesText = HIDDEN_CHANGES_SENTENCE.replace(/\.$/, '');

    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly storageApi = inject(StorageApiService);
    private readonly dialog = inject(Dialog);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.loadStorageTree();
        // Without the summary the matrix stays read-only.
        this.fileAccess.reloadIfMissing();
    }

    protected onRowsChange(matrixRows: MachineFileAccessRow[]): void {
        if (this.readonly()) return;
        const before = this.flowService.storageFilePermissions();
        // Rows of hidden files go back exactly as read: the matrix never changes them, but may hand back copies.
        const after = [
            ...matrixRows.flatMap((row) => (row.storage_file === null ? [] : [this.toFlowFilePermission(row)])),
            ...before.filter((row) => row.storage_file === null),
        ];
        if (storageFilePermissionsKey(after) === storageFilePermissionsKey(before)) return;
        this.previewFailure.set(null);
        this.removalQuestion(before, after)
            .pipe(
                switchMap((removal) =>
                    this.confirmEach([...(removal ? [removal] : []), ...this.wideningQuestions(before, after)])
                ),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (confirmed) => {
                    // The rows may have changed while a question was open (an undo); the answer was about `before`.
                    if (confirmed && this.flowService.storageFilePermissions() === before) {
                        // The refusal was about rows the person has now changed.
                        this.saveErrors.setFlowRefusal(null);
                        this.flowService.setStorageFilePermissions(after);
                    }
                },
                // Not knowing what a removal changes, nothing is removed.
                error: () => this.previewFailure.set(PREVIEW_FAILED_MESSAGE),
            });
    }

    /** "Remove all files": every row but those of hidden files, which the reader can't remove. */
    protected onRemoveAll(): void {
        if (this.readonly()) return;
        this.onRowsChange([]);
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
                // Rows still show by name; nothing can be picked to add.
                error: () => this.storageTreeState.set('failed'),
            });
    }

    /**
     * The nodes that use the row of `storageFileId`, each named once: the code, File Extractor and Audio nodes of the
     * unsaved flow that pick it, then the agent and task nodes the summary says it reaches, still on the canvas.
     */
    private usersOf(storageFileId: number): string[] {
        const pickers = this.flowService.nodes().filter((node) => picksStorageFile(node, storageFileId));
        const agentsAndTasks = this.fileAccess.nodesUsing(storageFileId).flatMap((reference) => {
            const node = this.canvasNodeOf(reference, AGENT_AND_TASK_TYPES);
            return node ? [node] : [];
        });
        return [...new Set<NodeModel>([...pickers, ...agentsAndTasks])].map((node) => node.node_name);
    }

    /**
     * The node on the canvas that the summary's `reference` is, of one of `types` (any by default); undefined when it is
     * no longer there.
     */
    private canvasNodeOf(
        reference: FlowStorageAccessSummaryNodeReference,
        types?: ReadonlySet<NodeType>
    ): NodeModel | undefined {
        return this.flowService
            .nodes()
            .find(
                (candidate) =>
                    (!types || types.has(candidate.type)) &&
                    candidate.backendId != null &&
                    this.fileAccess.isSummaryNodeOf(reference, candidate.type, candidate.backendId)
            );
    }

    /**
     * The question before `after` drops visible rows of `before`, built from one server preview of `after`; null when
     * no visible row is dropped or the drop changes nothing for any node. Fails when the preview fails.
     */
    private removalQuestion(
        before: readonly FlowFilePermission[],
        after: readonly FlowFilePermission[]
    ): Observable<ConfirmationDialogData | null> {
        const keptIds = new Set(after.map((row) => row.storage_file));
        const removedRows = before.filter((row) => row.storage_file !== null && !keptIds.has(row.storage_file));
        if (removedRows.length === 0) return of(null);
        const keptFolders = after
            .filter((row) => row.storage_file !== null)
            .map((row) => ({ path: this.pathOf(row) }))
            .filter((row) => row.path.endsWith('/'));
        const removed = removedRows.map((row): RemovedFlowFileRow => {
            const path = this.pathOf(row);
            const folder = decidingRow(path, keptFolders);
            return { path, folderPath: folder && folder.path !== path ? folder.path : null };
        });
        return this.fileAccess.previewAccess(after).pipe(map((preview) => flowFilesRemovalQuestion(removed, preview)));
    }

    /** One confirmation per row that nodes use and the change gives more actions on. */
    private wideningQuestions(
        before: readonly FlowFilePermission[],
        after: readonly FlowFilePermission[]
    ): ConfirmationDialogData[] {
        const afterById = new Map(after.flatMap((row) => (row.storage_file === null ? [] : [[row.storage_file, row]])));
        const asks: ConfirmationDialogData[] = [];
        for (const row of before) {
            if (row.storage_file === null) continue;
            const users = this.usersByStorageFileId().get(row.storage_file) ?? [];
            const changed = afterById.get(row.storage_file);
            if (users.length === 0 || !changed) continue;
            const path = escapeHtml(this.pathOf(row));
            const names = escapeHtml(users.join(', '));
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
     * The flow's row of a visible matrix row: the one shown when the matrix left it as it was, else its ticks. A row new
     * to the flow keeps the ticks it was copied with from its folder: adding it changes nothing.
     */
    private toFlowFilePermission(matrixRow: MachineFileAccessRow): FlowFilePermission {
        const listed = this.listedRows().find((candidate) => candidate.matrixRow === matrixRow);
        if (listed) return listed.source;
        const storageFileId = matrixRow.storage_file as number;
        const actions = FLOW_FILE_ACTIONS.filter((action) => matrixRow[matrixField(action)] === 'allow');
        const existing = this.flowService.storageFilePermissions().find((row) => row.storage_file === storageFileId);
        const path = this.storageItemById().get(storageFileId)?.path;
        const referenceNames = existing?.reference_names ?? (path ? { storage_file: path } : undefined);
        return { storage_file: storageFileId, actions, ...(referenceNames ? { reference_names: referenceNames } : {}) };
    }

    /** The visible rows of the unsaved flow, each at its path. */
    private visibleFlowFiles(): { path: string; actions: readonly FlowFileAction[] }[] {
        return this.flowService
            .storageFilePermissions()
            .filter((row) => row.storage_file !== null)
            .map((row) => ({ path: this.pathOf(row), actions: row.actions }));
    }

    private pathOf(row: FlowFilePermission): string {
        const item = row.storage_file === null ? undefined : this.storageItemById().get(row.storage_file);
        return item?.path ?? row.reference_names?.storage_file ?? '';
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

/** The reader's role actions that let them give `held` (see `READER_ACTION_CODES`). */
function readerActionCodes(held: readonly FlowFileAction[]): ActionCode[] {
    return [...new Set(held.flatMap((action) => READER_ACTION_CODES[action]))];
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
