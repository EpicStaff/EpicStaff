import { Dialog } from '@angular/cdk/dialog';
import { CdkConnectedOverlay, CdkOverlayOrigin, ConnectedPosition } from '@angular/cdk/overlay';
import { Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { RouterLink } from '@angular/router';
import {
    AppSvgIconComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    DialogShellComponent,
    MachineFileAccessListComponent,
    MachineFileAccessRow,
    MachineFileTreeNode,
    readerActionsToAllow,
    WarningNoteComponent,
} from '@shared/components';
import { ActionCode, FileAccessAction, NodeType } from '@shared/models';
import { decidingRow, escapeHtml, joinLabels } from '@shared/utils';
import { finalize, map, Observable, of, switchMap, take } from 'rxjs';

import {
    CreateFolderDialogComponent,
    CreateFolderDialogResult,
} from '../../../features/files/components/create-folder-dialog/create-folder-dialog.component';
import { StorageApiService } from '../../../features/files/services/storage-api.service';
import { FlowFilePathActions } from '../../core/helpers/flow-file-cover.util';
import { picksStorageFile } from '../../core/helpers/node-storage-access.util';
import { givenRequestedActions } from '../../core/helpers/surface-file-requests.util';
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
    SurfaceFileRequest,
} from '../../core/models/flow-storage-access-summary.model';
import { NodeModel } from '../../core/models/node.model';
import { FlowService } from '../../services/flow.service';
import { FlowFileAccessStore } from '../../services/flow-file-access.store';
import { FlowReadOnlyService } from '../../services/flow-readonly.service';
import { NodeSaveErrorsStore } from '../../services/node-save-errors.store';
import { storageFilePermissionsKey } from '../../utils/save/payload';
import {
    MissingFileAccessRow,
    MissingFileAccessWarningComponent,
} from '../node-panels/shared/missing-file-access-warning/missing-file-access-warning.component';
import { flowFilesRemovalQuestion, RemovedFlowFileRow } from './flow-files-removal-question.util';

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

/** What the nodes on the canvas ask for on one file or folder, and what some asking node does not get. */
interface AskedFileAccess {
    path: string;
    nodeNames: string[];
    asked: Set<FlowFileAction>;
    missing: Set<FlowFileAction>;
    affectedByHidden: boolean;
}

/** The storage limits on one path for one node still on the canvas, their actions joined in the text. */
interface ShownAccessNote {
    nodeName: string;
    path: string;
    text: string;
    /** The agent page to link; null when there is none to link. */
    agentDefinitionId: number | null;
}

/** What storage does on a note's path, unlike what the rows say, for the note's `actions` ("View and Edit"). */
const ACCESS_NOTE_TEXT: Readonly<Record<FlowStorageAccessNoteKind, (actions: string) => string>> = {
    // A listing note is always about List, which the sentence names.
    names_visible_in_listing: () => 'Closed for listing, yet its file names show when the folder above is listed.',
    closed_inside_open: (actions) => `${actions} allowed, yet storage can't open it: a folder above it is closed.`,
};

const PREVIEW_FAILED_MESSAGE =
    "Couldn't check what removing it changes for the nodes, so nothing was removed. Try again.";

/** The list of nodes opens under the "Used by" button, or above it near the bottom of the screen. */
const USAGE_POSITIONS: ConnectedPosition[] = [
    { originX: 'end', originY: 'bottom', overlayX: 'end', overlayY: 'top', offsetY: 4 },
    { originX: 'end', originY: 'top', overlayX: 'end', overlayY: 'bottom', offsetY: -4 },
];

const AGENT_AND_TASK_TYPES: ReadonlySet<NodeType> = new Set([NodeType.AGENT, NodeType.TASK]);

/**
 * The flow's Flow files: the files and folders its nodes may use, each with List / View / Edit / Delete. Edits change
 * the unsaved flow (one undo step each); the flow page saves them. Giving needs the reader's action (on a saved row's
 * folder: on everything inside it, as the summary says); taking away is free, confirmed when the reader could not give
 * it back. Widening a row that nodes use asks first and names the nodes. Removing rows asks the server what that
 * changes for each node (inside a folder it resets the item to the folder) and asks when something changes. On top,
 * the storage limits the summary tells of; at the bottom, read-only: what nodes ask for that the flow gives nothing or
 * less of, in the table of the nodes' panel note.
 */
@Component({
    selector: 'app-flow-files-dialog',
    imports: [
        AppSvgIconComponent,
        CdkConnectedOverlay,
        CdkOverlayOrigin,
        DialogShellComponent,
        MachineFileAccessListComponent,
        MissingFileAccessWarningComponent,
        RouterLink,
        WarningNoteComponent,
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
    /**
     * A change of the rows is under way: the server is asked what a removal changes, or the person is asked to confirm.
     * The rows those questions are about must not change meanwhile.
     */
    private readonly changePending = signal(false);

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
     * What the agent and task nodes still on the canvas ask for (as of the last save) that the flow gives nothing or less
     * of, a row per file or folder naming every node that asks: a permission shows as given when every node asking it
     * gets it. While the flow's rows are those the summary was made of, what the summary resolved (rows the reader can't
     * see included); after an edit, what the visible rows give by the rule of the panels' note (`givenByVisibleRows`): a
     * hidden row then gives nothing, as the reader can't tell what it covers.
     */
    protected readonly missingFileAccessRows = computed<MissingFileAccessRow[]>(() => {
        const resolvedBySummary = this.fileAccess.summarizesRows(this.flowService.storageFilePermissions());
        const flowFiles = this.visibleFlowFiles();
        const byStorageFileId = new Map<number, AskedFileAccess>();
        for (const summaryNode of this.fileAccess.nodes()) {
            const node = this.canvasNodeOf(summaryNode, AGENT_AND_TASK_TYPES);
            if (!node) continue;
            const requests = summaryNode.surface_file_requests;
            const given = resolvedBySummary
                ? requests.map((request) => request.given_actions)
                : givenByVisibleRows(requests, flowFiles);
            requests.forEach((request, index) => {
                let entry = byStorageFileId.get(request.storage_file);
                if (!entry) {
                    entry = {
                        path: request.reference_names.storage_file,
                        nodeNames: [],
                        asked: new Set(),
                        missing: new Set(),
                        affectedByHidden: false,
                    };
                    byStorageFileId.set(request.storage_file, entry);
                }
                for (const action of request.requested_actions) {
                    entry.asked.add(action);
                    if (!given[index].includes(action)) entry.missing.add(action);
                }
                if (!entry.nodeNames.includes(node.node_name)) entry.nodeNames.push(node.node_name);
                entry.affectedByHidden ||= request.affected_by_hidden === true;
            });
        }
        return [...byStorageFileId.values()]
            .filter((entry) => entry.missing.size > 0)
            .map(({ path, nodeNames, asked, missing, affectedByHidden }) => ({
                path,
                askedBy: nodeNames,
                requestedActions: FLOW_FILE_ACTIONS.filter((action) => asked.has(action)),
                givenActions: FLOW_FILE_ACTIONS.filter((action) => asked.has(action) && !missing.has(action)),
                affectedByHidden,
            }));
    });

    protected readonly missingFileAccessTitle = computed(
        () => `Asked by nodes, not fully given by this flow (${this.missingFileAccessRows().length})`
    );

    /**
     * The storage limits the summary tells of (as of the last save), on nodes still on the canvas: one note per node and
     * path, naming its actions.
     */
    protected readonly accessNotes = computed<ShownAccessNote[]>(() => {
        const byNodeAndPath = new Map<
            string,
            Omit<ShownAccessNote, 'text'> & { actionsByKind: Map<FlowStorageAccessNoteKind, Set<FlowFileAction>> }
        >();
        for (const note of this.fileAccess.accessNotes()) {
            const node = this.canvasNodeOf(note);
            if (!node) continue;
            const key = `${note.node_type}:${note.id}:${note.storage_file}`;
            let merged = byNodeAndPath.get(key);
            if (!merged) {
                merged = {
                    nodeName: node.node_name,
                    path: note.reference_names.storage_file,
                    agentDefinitionId: note.agent_definition_id,
                    actionsByKind: new Map(),
                };
                byNodeAndPath.set(key, merged);
            }
            const actions = merged.actionsByKind.get(note.kind) ?? new Set<FlowFileAction>();
            merged.actionsByKind.set(note.kind, actions.add(note.action));
        }
        return [...byNodeAndPath.values()].map(({ actionsByKind, ...note }) => ({
            ...note,
            text: [...actionsByKind]
                .map(([kind, actions]) =>
                    ACCESS_NOTE_TEXT[kind](
                        joinLabels(
                            FLOW_FILE_ACTIONS.filter((action) => actions.has(action)).map(
                                (action) => FLOW_FILE_ACTION_LABEL[action]
                            )
                        )
                    )
                )
                .join(' '),
        }));
    });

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
                ...(held ? { entity_actions_allowed: readerActionCodes(held, node.type) } : {}),
                ...(node.children ? { children: node.children.map(withHeldActions) } : {}),
            };
        };
        return this.storageTree().map(withHeldActions);
    });

    protected readonly refusal = computed(() => this.previewFailure() ?? this.saveErrors.flowRefusal());
    protected readonly usagePositions = USAGE_POSITIONS;

    private readonly confirmation = inject(ConfirmationDialogService);
    private readonly storageApi = inject(StorageApiService);
    private readonly dialog = inject(Dialog);
    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.loadStorageTree();
        // Without the summary the matrix stays read-only.
        this.fileAccess.reloadIfMissing();
    }

    /** A change while another is under way is not taken: the questions of the first are about the rows before it. */
    protected onRowsChange(matrixRows: MachineFileAccessRow[]): void {
        if (this.readonly() || this.changePending()) return;
        const before = this.flowService.storageFilePermissions();
        // Rows of hidden files go back exactly as read: the matrix never changes them, but may hand back copies.
        const after = [
            ...matrixRows.flatMap((row) => (row.storage_file === null ? [] : [this.toFlowFilePermission(row)])),
            ...before.filter((row) => row.storage_file === null),
        ];
        if (storageFilePermissionsKey(after) === storageFilePermissionsKey(before)) return;
        this.previewFailure.set(null);
        this.changePending.set(true);
        this.removalQuestion(before, after)
            .pipe(
                switchMap((removal) =>
                    this.confirmEach([...(removal ? [removal] : []), ...this.wideningQuestions(before, after)])
                ),
                finalize(() => this.changePending.set(false)),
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
    private visibleFlowFiles(): FlowFilePathActions[] {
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

/** The reader's role actions that let them give `held` on an item of `type`, as the matrix judges a cell. */
function readerActionCodes(held: readonly FlowFileAction[], type: ItemType): ActionCode[] {
    return [...new Set(held.flatMap((action) => readerActionsToAllow(toFileAccessAction(action), type)))];
}

/**
 * What `flowFiles` give of each of a node's `requests`, by the rule of the panels' note (`givenRequestedActions`): the
 * node asks an action on an item when the request deciding it (its own, else the nearest folder's above it) asks it.
 *
 * After an unsaved edit an inner folder request (one the server tells because the flow closes it inside an asked
 * folder) is judged here on what is given at or inside its path, while the server judges it on its path alone; saving
 * the flow brings back the server's numbers.
 */
function givenByVisibleRows(
    requests: readonly SurfaceFileRequest[],
    flowFiles: readonly FlowFilePathActions[]
): FlowFileAction[][] {
    const asked = requests.map((request) => ({
        path: request.reference_names.storage_file,
        requestedActions: request.requested_actions,
    }));
    const rowPaths = [...asked.map((request) => request.path), ...flowFiles.map((row) => row.path)];
    const asks = (action: FlowFileAction, path: string): boolean =>
        decidingRow(path, asked)?.requestedActions.includes(action) ?? false;
    return asked.map((request) => givenRequestedActions(request, flowFiles, rowPaths, asks));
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
