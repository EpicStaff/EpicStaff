import { Dialog } from '@angular/cdk/dialog';
import {
    afterNextRender,
    ChangeDetectionStrategy,
    ChangeDetectorRef,
    Component,
    computed,
    DestroyRef,
    effect,
    ElementRef,
    EventEmitter,
    inject,
    Injector,
    Input,
    input,
    NgZone,
    OnChanges,
    OnDestroy,
    OnInit,
    Output,
    output,
    signal,
    SimpleChanges,
    untracked,
    ViewChild,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormsModule } from '@angular/forms';
import { MatTooltipModule } from '@angular/material/tooltip';
import { IPoint, PointExtensions } from '@foblex/2d';
import {
    EFMarkerType,
    EFResizeHandleType,
    EFZoomDirection,
    F_CONNECTION_BUILDERS,
    FCanvasComponent,
    FCreateConnectionEvent,
    FCreateNodeEvent,
    FDragStartedEvent,
    FFlowComponent,
    FFlowModule,
    FReassignConnectionEvent,
    FZoomDirective,
    ICurrentSelection,
} from '@foblex/flow';
import {
    AppSvgIconComponent,
    AuthorshipDetailsSource,
    dialogShellConfig,
    Issue,
    IssuesPanelComponent,
    largeDialogShellConfig,
} from '@shared/components';
import { NODE_COLORS, NodeType, ShortcutParams } from '@shared/models';
import { SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { fromEvent, Subject } from 'rxjs';

import { CreateFlowTourActions } from '../../features/create-flow-tour/create-flow-tour-actions.service';
import { CREATE_FLOW_TOUR_ANCHORS } from '../../features/create-flow-tour/create-flow-tour-anchors';
import { GetGraphLightRequest, GraphContentDto } from '../../features/flows/models/graph.model';
import { PermissionsService } from '../../services/auth/permissions.service';
import { ToastService } from '../../services/notifications';
import { DomainDialogComponent, DomainDialogData } from '../components/domain-dialog/domain-dialog.component';
import { FlowActionPanelComponent } from '../components/flow-action-panel/flow-action-panel.component';
import { FlowBaseNodeComponent } from '../components/flow-base-node/flow-base-node.component';
import { FlowNodeVariablesOverlayComponent } from '../components/flow-base-node/flow-node-variables-overlay.component';
import { FlowExportImportButtonComponent } from '../components/flow-export-import-button/flow-export-import-button.component';
import { FlowFilesButtonComponent } from '../components/flow-files-button/flow-files-button.component';
import { FlowGraphContextMenuComponent } from '../components/flow-graph-context-menu/flow-graph-context-menu.component';
import { FlowSettingsPanelComponent } from '../components/flow-settings-panel/flow-settings-panel.component';
import { FlowShortcutsButtonComponent } from '../components/flow-shortcuts-button/flow-shortcuts-button.component';
import { CDT_ROUTE_CONTINUE_COPY } from '../components/node-panels/classification-decision-table-node-panel/cdt.constants';
import { NodePanelShellComponent } from '../components/node-panels/node-panel-shell/node-panel-shell.component';
import { NodesSearchComponent } from '../components/nodes-search/nodes-search.component';
import { NoteEditDialogComponent, NoteEditDialogData } from '../components/note-edit-dialog/note-edit-dialog.component';
import { NoteRegionHighlightComponent } from '../components/note-region-highlight/note-region-highlight.component';
import { UnusedNodesBarComponent } from '../components/unused-nodes-bar/unused-nodes-bar.component';
import { FLOW_ACTION_PERMISSIONS } from '../core/constants/flow-action-permissions';
import { HideOverflowingChildrenDirective } from '../core/directives/hide-overflowing-children.directive';
import { MouseTrackerDirective } from '../core/directives/mouse-tracker.directive';
import { WaypointTooltipDirective } from '../core/directives/waypoint-tooltip.directive';
import { PANEL_COMPONENT_MAP } from '../core/enums/node-panel.map';
import { computeRowSnapY } from '../core/helpers/cdt-row-snap.util';
import { codeSecretIds } from '../core/helpers/code-secret-ids.util';
import { buildInsertionConnections, findConnectionUnderNode } from '../core/helpers/drop-on-connection.util';
import { getMinimapClassForNode } from '../core/helpers/get-minimap-class.util';
import { defineSourceTargetPair, isConnectionValid } from '../core/helpers/helpers';
import { computeHoverContext, HoverContext } from '../core/helpers/hover-context.util';
import {
    CollisionBounds,
    findNearestFreePosition,
    getCollisionBounds,
    getExactBounds,
    GRID_CELL_SIZE,
    hasCollision,
    resolveOverlapsForNode,
    snapPointToGrid,
} from '../core/helpers/node-placement.utils';
import { normalizeTableNodeSize } from '../core/helpers/node-size.util';
import { subgraphFlowOptions, subgraphNodeRequest } from '../core/helpers/subgraph-flows.util';
import { findUnusedNodeIds } from '../core/helpers/unused-nodes.util';
import { CanvasPan, EDITOR_ACTIONS } from '../core/keymap/editor-actions';
import { flowIdOf } from '../core/keymap/shortcut-params';
import { FlowModel } from '../core/models/flow.model';
import { FlowViewport } from '../core/models/flow-viewport.model';
import { GraphNoteModel, NodeModel, StartNodeModel } from '../core/models/node.model';
import { CreateNodeRequest } from '../core/models/node-creation.types';
import { CustomPortId } from '../core/models/port.model';
import { FLOW_EDITOR_EXAMPLE } from '../core/providers/flow-editor-example.token';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import { CurvedPathBuilder } from '../core/routing/curved.path-builder';
import { OrthogonalPathBuilder } from '../core/routing/orthogonal.path-builder';
import { ClipboardData, ClipboardService, PasteResult } from '../services/clipboard.service';
import { FlowService } from '../services/flow.service';
import { FlowDiffStateService } from '../services/flow-diff-state.service';
import { FlowIssuesService } from '../services/flow-issues.service';
import {
    FILE_NODES_NEED_FILES_READ_MESSAGE,
    FlowReadOnlyService,
    TRIGGER_NODES_NEED_USE_MESSAGE,
} from '../services/flow-readonly.service';
import { FlowSettingsService } from '../services/flow-settings.service';
import { KeyValueEntryDraftsService } from '../services/key-value-entry-drafts.service';
import { KeymapService } from '../services/keymap.service';
import { NodeAuthorshipStore } from '../services/node-authorship.store';
import { NodeCreationDefaults, NodeFactoryService } from '../services/node-factory.service';
import { SidePanelService } from '../services/side-panel.service';
import { UndoRedoService } from '../services/undo-redo.service';
import { WebhookTriggerStatesStorageService } from '../services/webhook-trigger-states-storage.service';
import { createFlowConnection } from '../utils/connection.factory';
import { CodeChange, EdgeDiffStatus, FlowDiffCanvasState, jsonChangeFor } from '../utils/diff';
import { buildImportedFlowModel, normalizeFlowPorts } from '../utils/load';
import { FlowArrangeAnimatorService } from './flow-arrange-animator.service';
import { FlowImportExportService } from './flow-import-export-handler.service';
import { FlowReassignHandlerService, ReassignHandlerCallbacks } from './flow-reassign-handler.service';
import { FlowRoutingOrchestratorService } from './flow-routing-orchestrator.service';
import { FlowSelectionManagerService } from './flow-selection-manager.service';
import { NoteInteractionService } from './note-interaction.service';

/** How long a refused reassignment — and the same refusal when drawing a connection — stays on screen. */
const CONNECTION_REFUSED_TOAST_MS = 5000;

/** The hover title of a diff edge: colour is not its only status cue. An unchanged edge gets none. */
const EDGE_DIFF_TITLES: Partial<Record<EdgeDiffStatus, string>> = {
    added: 'Restore adds this connection',
    deleted: 'Restore removes this connection',
};

const CANVAS_PAN_STEP_PX = 40;

const CANVAS_PAN_FAST_STEP_PX = 200;

// One dot of the canvas background per arrow press, ten with Shift.
const SELECTION_MOVE_STEP_PX = GRID_CELL_SIZE;

const SELECTION_MOVE_FAST_STEP_PX = 10 * GRID_CELL_SIZE;

// How close to the visible edge a node moved by the arrows may come before the canvas follows it.
const SELECTION_FOLLOW_MARGIN_PX = 2 * GRID_CELL_SIZE;

/** The furthest focusing a node zooms out to fit it beside the side panel: below it the node is unreadable. */
const FOCUS_MIN_ZOOM = 0.5;

/** Horizontal gap between the flow's right edge and the nodes a partial import adds. */
const IMPORT_GAP_PX = 200;

@Component({
    selector: 'app-flow-graph',
    templateUrl: './flow-graph.component.html',
    styleUrls: ['../styles/_variables.scss', './flow-graph.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    host: {
        '(document:pointerup)': 'resetReassignHighlight()',
        '(document:pointercancel)': 'resetReassignHighlight()',
    },
    providers: [
        {
            provide: F_CONNECTION_BUILDERS,
            useValue: {
                orthogonal: new OrthogonalPathBuilder(),
                'adaptive-curve': new CurvedPathBuilder(),
            },
        },
        KeyValueEntryDraftsService,
        FlowArrangeAnimatorService,
        FlowImportExportService,
        FlowReassignHandlerService,
        FlowRoutingOrchestratorService,
        FlowSelectionManagerService,
        NoteInteractionService,
    ],
    imports: [
        FFlowModule,
        FZoomDirective,
        FormsModule,
        FlowBaseNodeComponent,
        FlowNodeVariablesOverlayComponent,
        MouseTrackerDirective,
        FlowGraphContextMenuComponent,
        FlowActionPanelComponent,
        UnusedNodesBarComponent,
        NodesSearchComponent,
        NodePanelShellComponent,
        FlowShortcutsButtonComponent,
        AppSvgIconComponent,
        WaypointTooltipDirective,
        HideOverflowingChildrenDirective,
        FlowExportImportButtonComponent,
        FlowFilesButtonComponent,
        MatTooltipModule,
        NoteRegionHighlightComponent,
        IssuesPanelComponent,
    ],
})
export class FlowGraphComponent implements OnInit, OnChanges, OnDestroy {
    @Input() flowState!: FlowModel;
    @Input() currentFlowId: number | null = null;
    public readonly availableFlows = input<GetGraphLightRequest[]>([]);
    @Input() flowName: string = '';
    @Input() initialNodeId: string | null = null;
    @Input() isSaving: boolean = false;
    @Input() hasUnsavedChanges: boolean = false;
    /** Applied once the canvas loads, instead of fitting the flow to the screen. */
    @Input() initialViewport: FlowViewport | null = null;
    /**
     * The statuses of a version diff canvas (`flowState` is then its union model, from
     * `buildUnionFlowModel`); `null` for a plain canvas.
     */
    public readonly diffState = input<FlowDiffCanvasState | null>(null);
    /** The nodes of a version preview (plain or diff) whose version referenced something that no longer exists. */
    public readonly missingReferenceNodeIds = input<ReadonlySet<string>>(new Set());

    @Output() save = new EventEmitter<FlowModel>();
    @Output() requestReload = new EventEmitter<void>();
    readonly openShortcuts = output<DOMRect>();
    /** Nodes were copied into this editor's clipboard. */
    readonly copied = output<void>();
    readonly extractToSubflow = output<Set<string>>();
    readonly unpackSubflow = output<string>();

    @ViewChild(FFlowComponent, { static: false })
    private fFlowComponent!: FFlowComponent;

    @ViewChild(FCanvasComponent, { static: true })
    private fCanvasComponent!: FCanvasComponent;

    @ViewChild(FZoomDirective, { static: true })
    private fZoomDirective!: FZoomDirective;

    @ViewChild('nodePanelShell', { static: false })
    private nodePanelShell?: NodePanelShellComponent;

    @ViewChild('ioOverlayLayer', { static: true })
    private ioOverlayLayerRef?: ElementRef<HTMLDivElement>;

    private nodesContainerEl: Element | null = null;
    private overlayNodesObserver: MutationObserver | null = null;

    @ViewChild(NodesSearchComponent) private nodesSearchComponent?: NodesSearchComponent;
    private readonly shortcutsAnchor = viewChild.required<ElementRef<HTMLElement>>('shortcutsAnchor');
    private readonly flowHost = viewChild.required('flowHost', { read: ElementRef<HTMLElement> });
    private readonly settingsButton = viewChild<ElementRef<HTMLButtonElement>>('settingsButton');
    private readonly domainButton = viewChild.required<ElementRef<HTMLButtonElement>>('domainButton');
    private readonly filesButton = viewChild(FlowFilesButtonComponent);
    private readonly exportImportButton = viewChild(FlowExportImportButtonComponent);

    public closeNodesSearch(): void {
        this.nodesSearchComponent?.closeSearch();
    }

    readonly GRID_CELL_SIZE = GRID_CELL_SIZE;
    private readonly MIN_HORIZONTAL_NODE_GAP = GRID_CELL_SIZE;
    protected readonly eMarkerType = EFMarkerType;
    protected readonly CONNECTION_DELETE_BUTTON_POSITION = 0.56;
    protected readonly eResizeHandleType = EFResizeHandleType;
    protected readonly NodeType = NodeType;
    protected readonly createFlowTourAnchors = CREATE_FLOW_TOUR_ANCHORS;

    protected mouseCursorPosition: IPoint = { x: 0, y: 0 };
    protected contextMenuPosition = signal<IPoint>({ x: 0, y: 0 });
    private lastPointer: IPoint | null = null;
    protected isLoaded = signal(false);
    protected showContextMenu = signal(false);
    /** The node menu is open; keys outside the canvas should leave the flow alone meanwhile. */
    public readonly isNodeMenuOpen = this.showContextMenu.asReadonly();
    private readonly arrangeAnimator = inject(FlowArrangeAnimatorService);
    protected readonly hasUnarrangedChanges = this.arrangeAnimator.hasUnarrangedChanges;
    protected readonly isArranging = this.arrangeAnimator.isArranging;
    protected readonly flowSettings = inject(FlowSettingsService);
    protected readonly noteInteraction = inject(NoteInteractionService);
    public smartRoutingEnabled = signal<boolean>(false);
    protected readonly hoveredConnectionId = signal<string | null>(null);
    public hoveredNodeId = signal<string | null>(null);

    public readonly selectionManager = inject(FlowSelectionManagerService);

    protected readonly noteDrawState = this.noteInteraction.noteDrawState;
    protected readonly noteDrawRect = this.noteInteraction.noteDrawRect;
    protected readonly activeNoteLinkedRegion = this.noteInteraction.activeNoteLinkedRegion;
    protected readonly isNoteRegionResizable = this.noteInteraction.isNoteRegionResizable;

    /** Gates every Foblex gesture that edits the graph (move, resize, rotate, connect, reassign, waypoints). */
    readonly editGestureTrigger = (): boolean =>
        !this.flowReadOnly.isReadOnly() && !this.noteInteraction.isDrawActive();

    /** Gates canvas panning — blocked during note area draw so raw pointer events drive the rectangle. */
    readonly canvasMoveTrigger = (event: MouseEvent | TouchEvent | WheelEvent): boolean =>
        !this.noteInteraction.isDrawActive() && this.selectionManager.canvasMoveTrigger(event);

    protected readonly canReadFiles = computed(() => this.permissions.meets(FLOW_ACTION_PERMISSIONS.files));

    protected readonly isAutoArrangeDisabled = computed(
        () =>
            this.isArranging() ||
            this.flowService.nodes().length - this.arrangeAnimator.pinnedNodeIds().size < 2 ||
            !this.hasUnarrangedChanges()
    );

    /** Selecting a node whose type has no side panel opens nothing, so the toolbar keeps its full width. */
    protected readonly isNodePanelShown = computed(() => {
        const node = this.sidePanelService.selectedNode();
        return !!node && !!PANEL_COMPONENT_MAP[node.type];
    });

    protected readonly nodeColorMap = computed<Map<string, string>>(() => {
        const map = new Map<string, string>();
        for (const node of this.flowService.nodes()) {
            map.set(node.id, NODE_COLORS[node.type]);
        }
        return map;
    });

    protected readonly sortedConnections = computed(() => {
        const backwardIds = this.routingOrchestrator.backwardConnectionIds();
        const hiddenIds = this.hiddenConnectionIds();
        const hoveredId = this.hoveredConnectionId();
        const selectedIds = this.selectionManager.selectedConnectionIds();
        const hoverPathIds = this.hoverContext()?.connectionIds ?? new Set<string>();

        const connections = [...this.flowService.visibleConnections()].filter(
            (connection) => !hiddenIds.has(connection.id)
        );
        // Built before the sort, so the computed always tracks the diff state.
        const deletedIds = new Set(
            connections
                .filter((connection) => this.flowDiffState.connectionStatus(connection.id) === 'deleted')
                .map((connection) => connection.id)
        );

        // DOM order is the paint order: a later connection is drawn on top. The `f-connection` host is not
        // positioned, so a z-index on it has no effect.
        return connections.sort((a, b) => {
            // Hovered connection on top of everything
            const aHovered = a.id === hoveredId ? 1 : 0;
            const bHovered = b.id === hoveredId ? 1 : 0;
            if (aHovered !== bHovered) return aHovered - bHovered;

            // Selected, or on the hovered node's path, above normal
            const aRaised = selectedIds.has(a.id) || hoverPathIds.has(a.id) ? 1 : 0;
            const bRaised = selectedIds.has(b.id) || hoverPathIds.has(b.id) ? 1 : 0;
            if (aRaised !== bRaised) return aRaised - bRaised;

            // Version diff: an edge a restore removes goes under the rest, so an added edge into the same
            // port stays visible. The live editor has none.
            const aDeleted = deletedIds.has(a.id) ? 1 : 0;
            const bDeleted = deletedIds.has(b.id) ? 1 : 0;
            if (aDeleted !== bDeleted) return bDeleted - aDeleted;

            const aBackward = backwardIds.has(a.id) ? 1 : 0;
            const bBackward = backwardIds.has(b.id) ? 1 : 0;
            return aBackward - bBackward;
        });
    });

    protected readonly hoverContext = computed<HoverContext | null>(() => {
        // Suppress dimming while the user is dragging/resizing a note's linked region,
        // or while a note with a visible region is selected (dimming would hide the note and area).
        if (this.noteInteraction.regionResizeActive()) return null;
        if (this.noteInteraction.isNoteRegionResizable()) return null;
        const nodeId = this.hoveredNodeId();
        const nodes = this.flowService.nodes();
        if (!nodeId || !nodes.some((n) => n.id === nodeId)) return null;
        const connections = this.flowService.connections();
        if (!connections.some((c) => c.sourceNodeId === nodeId || c.targetNodeId === nodeId)) return null;
        return computeHoverContext(nodeId, nodes, connections);
    });

    protected readonly unusedNodeIds = computed<ReadonlySet<string>>(() =>
        this.flowSettings.highlightUnusedNodes()
            ? findUnusedNodeIds(this.flowService.nodes(), this.flowService.connections())
            : new Set()
    );

    /** Left to right, then top to bottom — the order the unused-nodes bar steps through them. */
    protected readonly unusedNodesInCanvasOrder = computed(() =>
        this.flowService
            .nodes()
            .filter((node) => this.unusedNodeIds().has(node.id))
            .sort((first, second) => first.position.x - second.position.x || first.position.y - second.position.y)
    );

    protected getMinimapClasses(node: NodeModel): string[] {
        const status = this.flowDiffState.nodeStatus(node.id);
        const classes = status ? [`diff-${status}`] : getMinimapClassForNode(node);
        return this.unusedNodeIds().has(node.id) ? [...classes, 'is-unused'] : classes;
    }

    /** The node may not be changed here, so it cannot be dragged either (a trigger node without Flows:Use). */
    public isNodeReadOnly(node: NodeModel): boolean {
        return this.flowReadOnly.isNodeTypeReadOnly(node.type);
    }

    /** The example page points this node out; never outside an example. */
    protected isHighlightedByExample(node: NodeModel): boolean {
        return node.nodeUuid !== null && (this.example?.highlightedNodeUuids().has(node.nodeUuid) ?? false);
    }

    public getNodeZIndex(node: NodeModel): number {
        if (this.hoveredNodeId() === node.id) return 1000;
        // A node a restore removes is drawn behind the rest. Hover lifts it above; so does selection, through
        // the node's `.f-selected` rule (z-index 1000 !important).
        if (this.flowDiffState.nodeStatus(node.id) === 'deleted') return 1;
        return Math.max(2, 500 - Math.floor(Math.max(0, node.position?.y ?? 0) / 10));
    }

    /** `null` (no title) for an unchanged edge and off a diff canvas. */
    protected connectionDiffTitle(connectionId: string): string | null {
        const status = this.flowDiffState.connectionStatus(connectionId);
        return status ? (EDGE_DIFF_TITLES[status] ?? null) : null;
    }

    private readonly destroy$ = new Subject<void>();
    private draggedNodeIds = new Set<string>();
    private draggingElements = new Set<string>();
    private isDragging = false;
    private readonly hiddenConnectionIds = signal<Set<string>>(new Set<string>());
    protected readonly reassignHandler = inject(FlowReassignHandlerService);

    /** Version preview: read-only (via flowReadOnly), and import/export and files are hidden. */
    protected readonly isPreview = inject(FLOW_EDITOR_PREVIEW);
    /** A catalog example: no flow is open, so there are no Flow settings to change. */
    protected readonly example = inject(FLOW_EDITOR_EXAMPLE);
    protected readonly flowService = inject(FlowService);
    protected readonly routingOrchestrator = inject(FlowRoutingOrchestratorService);
    protected readonly sidePanelService = inject(SidePanelService);
    protected readonly flowReadOnly = inject(FlowReadOnlyService);
    protected readonly flowDiffState = inject(FlowDiffStateService);
    protected readonly flowIssues = inject(FlowIssuesService);
    private readonly undoRedoService = inject(UndoRedoService);
    private readonly webhookTriggerStates = inject(WebhookTriggerStatesStorageService);
    private readonly clipboardService = inject(ClipboardService);
    private readonly nodeFactory = inject(NodeFactoryService);
    private readonly cd = inject(ChangeDetectorRef);
    private readonly dialog = inject(Dialog);
    private readonly toastService = inject(ToastService);
    private readonly importExportHandler = inject(FlowImportExportService);
    /** The flow page's store in the live editor, the preview's own (empty) one in a version preview. */
    private readonly nodeAuthorshipStore = inject(NodeAuthorshipStore);
    private readonly injector = inject(Injector);
    private readonly hostElement = inject<ElementRef<HTMLElement>>(ElementRef);
    protected readonly keymap = inject(KeymapService);
    private readonly permissions = inject(PermissionsService);
    private readonly destroyRef = inject(DestroyRef);
    private tourEditorTeardown: (() => void) | null = null;
    private tourActionsRef: CreateFlowTourActions | null = null;
    protected readonly tourPaletteReadOnly = computed(() => this.tourActionsRef?.paletteSelectionLocked() ?? false);
    protected readonly tourPanelReadOnly = computed(() => this.tourActionsRef?.panelSelectionLocked() ?? false);
    private readonly ngZone = inject(NgZone);
    /** Set by `fitAfterNextFlowChange` or `restoreAfterNextFlowChange`, used up when the next `flowState` is applied. */
    private viewportOnNextFlowChange: FlowViewport | 'fit' | null = null;

    // Start from the current count so a canvas re-created after an earlier save request
    // (e.g. when leaving version preview) does not replay it. untracked: this initialiser runs
    // while the parent template is rendering and must not subscribe that view to the signal.
    private lastSeenFullSaveRequest = untracked(() => this.sidePanelService.fullSaveRequest());

    constructor() {
        this.noteInteraction.hoveredNodeId = () => this.hoveredNodeId();
        this.registerShortcuts();

        effect(() => {
            const requestCount = this.sidePanelService.fullSaveRequest();
            if (requestCount > this.lastSeenFullSaveRequest) {
                this.lastSeenFullSaveRequest = requestCount;
                this.emitSave();
            }
        });

        effect(() => {
            this.flowSettings.edgeStyle(); // track the signal
            untracked(() => this.routingOrchestrator.rerouteSegmentConnections());
        });

        // `f-canvas` uses selective content projection and drops any element that
        // doesn't match one of its slots, so the overlay layer is rendered outside
        // `<f-flow>` and moved in here once the canvas's internal containers exist.
        afterNextRender(
            () => {
                this.moveOverlayLayerIntoCanvas();
                this.setupOverlayTransformSync();
                this.trackPointerOverCanvas();
            },
            { injector: this.injector }
        );
    }

    private registerShortcuts(): void {
        const options = { destroyRef: this.destroyRef };
        this.keymap.register('editing.copy', () => this.onCopy(), options);
        this.keymap.register('editing.paste', () => this.onPaste(), options);
        this.keymap.register('editing.delete', () => this.onDelete(), options);
        this.keymap.register('editing.undo', () => this.onUndo(), options);
        this.keymap.register('editing.redo', () => this.onRedo(), options);
        this.keymap.register('editing.escape', () => this.onEscapeKey(), { ...options, allowInEditable: true });
        this.keymap.register(
            'navigating.shortcuts',
            () => this.onOpenShortcuts(this.shortcutsAnchor().nativeElement),
            options
        );
        for (const action of EDITOR_ACTIONS) {
            if ('nodeType' in action && !('param' in action)) {
                const request: CreateNodeRequest = { type: action.nodeType };
                this.keymap.register(action.id, () => this.onNodeShortcut(request), options);
            }
        }
        this.keymap.register('node.subgraph', (_event, { params }) => this.onSubgraphShortcut(params), options);
        this.registerToolbarShortcuts();
        // The keys zoom around the middle of the visible canvas; the wheel zooms at the pointer.
        const zoomOptions = { destroyRef: this.destroyRef, when: () => !this.showContextMenu() };
        this.keymap.register('zoom.in', () => this.fZoomDirective.zoomIn(), zoomOptions);
        this.keymap.register('zoom.out', () => this.fZoomDirective.zoomOut(), zoomOptions);
        for (const action of EDITOR_ACTIONS) {
            if ('pan' in action) {
                const pan = action.pan;
                this.keymap.register(action.id, (event) => this.onArrowShortcut(event, pan), {
                    ...options,
                    runOutsideAngular: true,
                    when: (event) => this.isCanvasKeyTarget(event.target),
                });
            }
            if ('moveSelection' in action) {
                const move = action.moveSelection;
                this.keymap.register(action.id, (event) => this.moveSelectedNodes(event, move), {
                    ...options,
                    when: (event) => this.isCanvasKeyTarget(event.target) && this.hasSelectedNodes(),
                });
            }
        }
    }

    // Each key does what its toolbar button does. Where the button is not shown (read-only, preview, permissions)
    // the key says why, as node keys do. The keymap already keeps these keys away from text fields and dialogs.
    private registerToolbarShortcuts(): void {
        // The node menu's backdrop takes any click on the toolbar while it is open.
        const options = { destroyRef: this.destroyRef, when: () => !this.showContextMenu() };
        this.keymap.register('flow.auto-arrange', () => this.onAutoArrangeShortcut(), options);
        this.keymap.register('flow.add-files', () => this.onAddFilesShortcut(), options);
        this.keymap.register('flow.export-import', () => this.onExportImportShortcut(), options);
        this.keymap.register('flow.extract-subflow', () => this.onExtractToSubflowShortcut(), options);
        this.keymap.register('flow.settings', () => this.onSettingsShortcut(), options);
        this.keymap.register('flow.domain', () => this.onDomainClick(), options);
    }

    private onAutoArrangeShortcut(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        if (!this.isAutoArrangeDisabled()) {
            this.onAutoArrange();
        }
    }

    // Without Files:Read or a flow id there is no files button, but the flow is not read-only: nothing to say.
    private onAddFilesShortcut(): void {
        if (this.isPreview) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        this.filesButton()?.openDialog();
    }

    // The menu is not there in a version preview, and empty without Flows:Export and Flows:Update.
    private onExportImportShortcut(): void {
        const menu = this.exportImportButton();
        if (!menu?.canUseMenu()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        menu.toggleMenuFromKeyboard();
    }

    // An example has no flow whose settings could change, so it has no Flow settings button.
    private onSettingsShortcut(): void {
        if (this.example) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        this.openSettings();
    }

    private onExtractToSubflowShortcut(): void {
        if (this.isPreview) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        this.onExtractToSubflow();
    }

    private isCanvasKeyTarget(target: EventTarget | null): boolean {
        if (!(target instanceof Node)) {
            return false;
        }
        return target === target.ownerDocument?.body || this.flowHost().nativeElement.contains(target);
    }

    // With nodes selected the plain arrows move them; Ctrl/Cmd + arrow still pans fast.
    private onArrowShortcut(event: KeyboardEvent, pan: CanvasPan): void {
        if (!pan.fast && this.hasSelectedNodes()) {
            this.ngZone.run(() => this.moveSelectedNodes(event, pan));
            return;
        }
        this.onPanShortcut(pan);
    }

    private hasSelectedNodes(): boolean {
        return this.selectionManager.selectedNodeIds().length > 0;
    }

    private moveSelectedNodes(event: KeyboardEvent, move: CanvasPan): void {
        if (this.isDialogOpen() || this.showContextMenu()) {
            return;
        }
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        const selectedIds = new Set(this.selectionManager.selectedNodeIds());
        const selected = this.flowService.nodes().filter((node) => selectedIds.has(node.id));
        const movable = selected.filter((node) => !this.isNodeReadOnly(node));
        // Like a drag, a selection with nodes that cannot move says so; the others still move.
        const blocked = selected.find((node) => this.isNodeReadOnly(node));
        if (blocked && !event.repeat) {
            this.flowReadOnly.notifyNodeTypeBlocked(blocked.type);
        }
        if (movable.length === 0) {
            return;
        }
        // A held key is one undo step, like one drag.
        if (!event.repeat) {
            this.undoRedoService.stateChanged();
        }
        this.arrangeAnimator.markUnarranged();
        const step = move.fast ? SELECTION_MOVE_FAST_STEP_PX : SELECTION_MOVE_STEP_PX;
        const moved = movable.map((node) => ({
            ...node,
            position: {
                x: this.snapToGrid(node.position.x) + move.x * step,
                y: this.snapToGrid(node.position.y) + move.y * step,
            },
        }));
        moved.forEach((node) => this.flowService.updateNode(node));
        this.routingOrchestrator.rerouteSegmentConnections();
        this.followMovedNodes(moved, move, step);
    }

    // The canvas follows nodes moved past the visible edge, in the direction of the move, by how far they went past it
    // but never more than the step: a selection that was already off screen (Ctrl+A on a large flow) scrolls along
    // with it step by step instead of jumping to its far edge.
    private followMovedNodes(nodes: readonly NodeModel[], move: CanvasPan, step: number): void {
        const canvas = this.fCanvasComponent;
        const view = this.visibleCanvasRect();
        if (!canvas?.transform || !view) {
            return;
        }
        const { position, scaledPosition, scale } = canvas.transform;
        const offset = PointExtensions.sum(position, scaledPosition);
        const left = Math.min(...nodes.map((node) => node.position.x)) * scale + offset.x;
        const top = Math.min(...nodes.map((node) => node.position.y)) * scale + offset.y;
        const right = Math.max(...nodes.map((node) => node.position.x + node.size.width)) * scale + offset.x;
        const bottom = Math.max(...nodes.map((node) => node.position.y + node.size.height)) * scale + offset.y;
        const maxShift = step * scale;
        const shiftX =
            move.x > 0
                ? Math.max(-maxShift, Math.min(0, view.right - right))
                : move.x < 0
                  ? Math.min(maxShift, Math.max(0, view.left - left))
                  : 0;
        const shiftY =
            move.y > 0
                ? Math.max(-maxShift, Math.min(0, view.bottom - bottom))
                : move.y < 0
                  ? Math.min(maxShift, Math.max(0, view.top - top))
                  : 0;
        if (shiftX === 0 && shiftY === 0) {
            return;
        }
        canvas.transform.position = PointExtensions.initialize(position.x + shiftX, position.y + shiftY);
        canvas.redraw();
        canvas.emitCanvasChangeEvent();
    }

    /** The part of the canvas the user sees, in canvas host pixels, inset by the follow margin; null before layout. */
    private visibleCanvasRect(): { left: number; top: number; right: number; bottom: number } | null {
        const host = this.flowHost().nativeElement.getBoundingClientRect();
        if (host.width === 0 || host.height === 0) {
            return null;
        }
        // The side panel covers the right of the canvas.
        const visibleRight = Math.min(host.right, this.nodePanelShell?.panelLeftEdge() ?? host.right) - host.left;
        if (visibleRight <= 2 * SELECTION_FOLLOW_MARGIN_PX) {
            return null;
        }
        return {
            left: SELECTION_FOLLOW_MARGIN_PX,
            top: SELECTION_FOLLOW_MARGIN_PX,
            right: visibleRight - SELECTION_FOLLOW_MARGIN_PX,
            bottom: host.height - SELECTION_FOLLOW_MARGIN_PX,
        };
    }

    private onPanShortcut(pan: CanvasPan): void {
        const canvas = this.fCanvasComponent;
        if (!canvas || this.isDialogOpen() || this.showContextMenu()) {
            return;
        }
        const step = pan.fast ? CANVAS_PAN_FAST_STEP_PX : CANVAS_PAN_STEP_PX;
        const position = canvas.getPosition();
        canvas.transform.position = PointExtensions.initialize(position.x - pan.x * step, position.y - pan.y * step);
        canvas.redraw();
        canvas.emitCanvasChangeEvent();
    }

    private onSubgraphShortcut(params: ShortcutParams | null): void {
        const flowId = flowIdOf(params);
        const flow = subgraphFlowOptions(this.availableFlows(), this.currentFlowId).find(
            (candidate) => candidate.id === flowId
        );
        if (flow) {
            this.onNodeShortcut(subgraphNodeRequest(flow));
        }
    }

    private onNodeShortcut(request: CreateNodeRequest): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        if (this.isEditingLocked() || this.showContextMenu()) {
            return;
        }
        this.addNodeAt(request, this.lastPointer);
    }

    private trackPointerOverCanvas(): void {
        const host = this.flowHost().nativeElement;
        this.ngZone.runOutsideAngular(() => {
            fromEvent<PointerEvent>(host, 'pointermove')
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((event) => {
                    const overMinimap = event.target instanceof Element && event.target.closest('f-minimap') !== null;
                    this.lastPointer = overMinimap ? null : { x: event.clientX, y: event.clientY };
                });
            fromEvent(host, 'pointerleave')
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe(() => (this.lastPointer = null));
        });
    }

    private moveOverlayLayerIntoCanvas(): void {
        const layer = this.ioOverlayLayerRef?.nativeElement;
        const canvas = this.hostElement.nativeElement.querySelector('f-canvas');
        const nodesContainer = canvas?.querySelector('.f-nodes-container');
        if (!layer || !canvas || !nodesContainer) return;

        canvas.insertBefore(layer, nodesContainer);
        this.nodesContainerEl = nodesContainer;
    }

    // foblex rewrites a dragged node's inline `transform` continuously; mirroring it onto
    // the matching overlay (instead of binding the overlay to `node.position`) is the only
    // way the overlay tracks the node mid-drag rather than jumping on drop.
    private setupOverlayTransformSync(): void {
        const nodesContainer = this.nodesContainerEl;
        if (!nodesContainer) return;

        this.overlayNodesObserver = new MutationObserver((mutations) => {
            for (const mutation of mutations) {
                if (mutation.type === 'attributes' && mutation.target instanceof HTMLElement) {
                    this.syncOverlayTransform(mutation.target);
                } else if (mutation.type === 'childList') {
                    this.syncAllOverlayTransforms();
                }
            }
        });
        this.overlayNodesObserver.observe(nodesContainer, {
            attributes: true,
            attributeFilter: ['style'],
            subtree: true,
            childList: true,
        });

        this.syncAllOverlayTransforms();
    }

    private syncOverlayTransform(nodeEl: HTMLElement): void {
        const layer = this.ioOverlayLayerRef?.nativeElement;
        const nodeId = nodeEl.getAttribute('data-f-node-id');
        if (!layer || !nodeId) return;

        const overlayEl = layer.querySelector<HTMLElement>(`[data-overlay-node-id="${nodeId}"]`);
        if (!overlayEl) return;

        overlayEl.style.transform = nodeEl.style.transform;
    }

    private syncAllOverlayTransforms(): void {
        const nodesContainer = this.nodesContainerEl;
        if (!nodesContainer) return;

        nodesContainer
            .querySelectorAll<HTMLElement>('[data-f-node-id]')
            .forEach((nodeEl) => this.syncOverlayTransform(nodeEl));
    }

    public ngOnInit(): void {
        // The canvas dots of trigger nodes show their triggers' Online state, which another tab or user may have
        // switched since it was listed: the opened flow's trigger nodes list the triggers again (one request, none
        // without trigger nodes). Before the flow is applied, so its nodes, created after this, find the list stale.
        // Once the last canvas is destroyed, the states stop following trigger changes made elsewhere in the app.
        this.destroyRef.onDestroy(this.webhookTriggerStates.attachCanvas());
        this.flowDiffState.setState(this.diffState());
        this.flowDiffState.setMissingReferenceNodeIds(this.missingReferenceNodeIds());
        this.applyIncomingFlowState(this.flowState);
        if (this.initialNodeId) {
            this.sidePanelService.setSelectedNodeId(this.initialNodeId);
        }
        this.registerTourHandles();
    }

    public ngOnChanges(changes: SimpleChanges): void {
        // Before the flow: applying a flow depends on whether it is a diff canvas.
        if (changes['diffState'] && !changes['diffState'].firstChange) {
            this.flowDiffState.setState(this.diffState());
        }
        if (changes['missingReferenceNodeIds'] && !changes['missingReferenceNodeIds'].firstChange) {
            this.flowDiffState.setMissingReferenceNodeIds(this.missingReferenceNodeIds());
        }
        // Another flow opened in this canvas (the page keeps it when the route moves to another flow).
        // Its trigger nodes list the triggers' Online states again, as for a flow opened in a new canvas.
        if (changes['currentFlowId'] && !changes['currentFlowId'].firstChange) {
            this.webhookTriggerStates.refreshOnNextLoad();
        }
        if (changes['flowState'] && !changes['flowState'].firstChange) {
            this.applyIncomingFlowState(this.flowState);
            const viewport = this.viewportOnNextFlowChange;
            if (viewport !== null) {
                this.viewportOnNextFlowChange = null;
                setTimeout(() => {
                    if (viewport === 'fit') {
                        this.fCanvasComponent.fitToScreen({ x: 200, y: 100 }, false);
                    } else {
                        this.applyViewport(viewport);
                    }
                }, 0);
            }
        }
        if (changes['initialNodeId'] && changes['initialNodeId'].currentValue) {
            this.sidePanelService.setSelectedNodeId(changes['initialNodeId'].currentValue);
        }
        if (changes['isSaving'] && changes['isSaving'].currentValue === true) {
            this.onCloseContextMenu();
        }
    }

    public ngOnDestroy(): void {
        this.arrangeAnimator.cancelAnimation();
        this.overlayNodesObserver?.disconnect();
        this.destroy$.next();
        this.destroy$.complete();
        this.tourEditorTeardown?.();
        this.tourEditorTeardown = null;
        this.tourActionsRef = null;
    }

    /**
     * Wires this editor into the Create Flow tour: signals the tour watches advance on (context menu open,
     * settings panel open, a Python node exists, Start → latest Python connected), plus the methods the tour's
     * Back/forward handlers call to put the editor in the right state again.
     */
    private registerTourHandles(): void {
        // Latest Python node by canvas index — the most recently created one is the last of its type in the list.
        const latestPythonNode = computed(() => {
            const pythonNodes = this.flowService.nodes().filter((n) => n.type === NodeType.PYTHON);
            return pythonNodes.length ? pythonNodes[pythonNodes.length - 1] : null;
        });
        const startNode = computed(() => this.flowService.nodes().find((n) => n.type === NodeType.START) ?? null);
        const isContextMenuOpen = computed(() => this.showContextMenu());
        const isNodeSettingsPanelOpen = computed(() => {
            const selected = this.sidePanelService.selectedNode();
            return !!selected && !!PANEL_COMPONENT_MAP[selected.type];
        });
        const hasPythonNode = computed(() => latestPythonNode() !== null);
        const hasConnectionStartToLatestPython = computed(() => {
            const start = startNode();
            const python = latestPythonNode();
            if (!start || !python) return false;
            return this.flowService
                .connections()
                .some((conn) => conn.sourceNodeId === start.id && conn.targetNodeId === python.id);
        });

        const tourActions = this.injector.get(CreateFlowTourActions);
        this.tourActionsRef = tourActions;
        this.tourEditorTeardown = tourActions.registerFlowEditor({
            isContextMenuOpen,
            isNodeSettingsPanelOpen,
            hasPythonNode,
            hasConnectionStartToLatestPython,
            closeContextMenu: () => this.onCloseContextMenu(),
            openContextMenuAtDefaultPosition: () => {
                const host = this.flowHost().nativeElement.getBoundingClientRect();
                this.contextMenuPosition.set({
                    x: host.left + host.width / 2,
                    y: host.top + host.height / 2,
                });
                this.showContextMenu.set(true);
            },
            removeLatestPythonNode: () => {
                // Back step must undo its own node creation; bypass the lock intentionally.
                const python = latestPythonNode();
                if (!python) return;
                this.arrangeAnimator.markUnarranged();
                this.deleteSelections({
                    fNodeIds: [python.id],
                    fGroupIds: [],
                    fConnectionIds: [],
                });
            },
            closeNodeSettingsPanel: () => this.sidePanelService.clearSelection(),
            openLatestPythonNodePanel: () => {
                const python = latestPythonNode();
                if (python) void this.sidePanelService.trySelectNode(python);
            },
            removeConnectionStartToLatestPython: () => {
                const start = startNode();
                const python = latestPythonNode();
                if (!start || !python) return;
                const connection = this.flowService
                    .connections()
                    .find((conn) => conn.sourceNodeId === start.id && conn.targetNodeId === python.id);
                if (connection) {
                    this.deleteSelections({
                        fNodeIds: [],
                        fGroupIds: [],
                        fConnectionIds: [connection.id],
                    });
                }
            },
        });
    }

    public onInitialized(): void {
        this.isLoaded.set(true);
        setTimeout(() => {
            this.routingOrchestrator.rerouteSegmentConnections();
            if (this.initialViewport) {
                this.applyViewport(this.initialViewport);
            } else {
                this.fCanvasComponent.fitToScreen({ x: 200, y: 100 }, false);
                if (this.flowService.nodes().length === 1) {
                    this.fCanvasComponent.setScale(0.1);
                }
            }
            this.cd.detectChanges();
        }, 0);
    }

    /** Leaves multi-select and clears the node and connection selection, e.g. before the host binds another canvas. */
    public clearCanvasSelection(): void {
        this.selectionManager.multiSelectActive.set(false);
        this.selectionManager.clearSelection();
        this.fFlowComponent?.select([], []);
    }

    /** Fits the flow to the screen once the next `flowState` is applied, e.g. when the host binds another canvas. */
    public fitAfterNextFlowChange(): void {
        this.viewportOnNextFlowChange = 'fit';
    }

    /** Shows `viewport` once the next `flowState` is applied, e.g. when the host opens another flow on this canvas. */
    public restoreAfterNextFlowChange(viewport: FlowViewport): void {
        this.viewportOnNextFlowChange = viewport;
    }

    /** The current pan and zoom, or null before the canvas exists. */
    public captureViewport(): FlowViewport | null {
        const transform = this.fCanvasComponent?.transform;
        if (!transform) return null;
        return { position: PointExtensions.sum(transform.position, transform.scaledPosition), scale: transform.scale };
    }

    private readonly reassignCallbacks: ReassignHandlerCallbacks = {
        detectChanges: () => this.cd.detectChanges(),
        queryConnectionElement: (connectionId) =>
            this.hostElement.nativeElement.querySelector(`f-connection[id="${CSS.escape(connectionId)}"]`),
    };

    public onFlowMouseDown(event: MouseEvent): void {
        const isLocked = event.shiftKey || this.selectionManager.multiSelectActive() || this.isEditingLocked();
        this.reassignHandler.handleMouseDown(event, isLocked, this.fFlowComponent, this.reassignCallbacks);
    }

    public onReassignConnection(event: FReassignConnectionEvent): void {
        if (this.reassignHandler.onReassignConnection(event)) {
            this.arrangeAnimator.markUnarranged();
        }
    }

    public onConnectionAdded(event: FCreateConnectionEvent): void {
        this.arrangeAnimator.markUnarranged();
        this.undoRedoService.stateChanged();

        const { fOutputId, fInputId } = event;

        if (!fInputId) {
            console.warn('Connection event received without an input ID:', event);
            return;
        }

        if (!isConnectionValid(fOutputId as CustomPortId, fInputId as CustomPortId)) {
            console.warn('Connection is invalid and will not be added:', fOutputId, fInputId);
            return;
        }

        const pair = defineSourceTargetPair(fOutputId as CustomPortId, fInputId as CustomPortId);
        if (!pair) {
            console.warn('Failed to define source-target pair for ports:', fOutputId, fInputId);
            return;
        }

        const currentConnections = this.flowService.connections();

        const isDuplicate = currentConnections.some(
            (conn) => conn.sourcePortId === pair.sourcePortId && conn.targetPortId === pair.targetPortId
        );
        if (isDuplicate) {
            console.warn('Duplicate connection detected, ignoring:', `${pair.sourcePortId}+${pair.targetPortId}`);
            return;
        }

        if (this.reassignHandler.hasOccupiedPort(pair.sourcePortId, pair.targetPortId, currentConnections)) {
            this.toastService.warning('This port already has a connection', 4000, 'bottom-right');
            return;
        }

        if (this.reassignHandler.isRoutePortBlocked(pair.sourcePortId)) {
            this.toastService.warning(
                CDT_ROUTE_CONTINUE_COPY.routePortBlockedByContinue,
                CONNECTION_REFUSED_TOAST_MS,
                'bottom-right'
            );
            return;
        }

        const sourceNodeId = pair.sourcePortId.split('_')[0];
        const targetNodeId = pair.targetPortId.split('_')[0];

        const newConnection = createFlowConnection(
            sourceNodeId,
            targetNodeId,
            pair.sourcePortId as CustomPortId,
            pair.targetPortId as CustomPortId
        );

        this.flowService.addConnection(newConnection);
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    /**
     * Allowed in read-only mode too: copying reads the flow, and the preview hands the copy to the live editor.
     * On a diff canvas, nodes a restore removes are left out: they are not part of the version.
     */
    public onCopy(): void {
        if (this.isDialogOpen()) {
            return;
        }

        const previousClipboard = this.clipboardService.getClipboardData();
        const selection: ICurrentSelection = this.fFlowComponent.getSelection();
        const copyableNodeIds = selection.fNodeIds.filter(
            (nodeId) => this.flowDiffState.nodeStatus(nodeId) !== 'deleted'
        );
        if (copyableNodeIds.length < selection.fNodeIds.length) {
            this.toastService.info('Nodes that a restore would remove cannot be copied', 3000, 'bottom-right');
        }
        this.clipboardService.copy({ ...selection, fNodeIds: copyableNodeIds });
        if (this.clipboardService.getClipboardData() !== previousClipboard) {
            if (this.flowDiffState.isActive()) this.keepVersionPartOfClipboard();
            this.copied.emit();
        }
    }

    public onPaste(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        this.arrangeAnimator.markUnarranged();
        if (this.isEditingLocked()) {
            return;
        }

        const clipboardData = this.clipboardService.getClipboardData();
        if (!clipboardData) {
            return;
        }

        const pastePosition = this.mouseCursorPosition
            ? snapPointToGrid(this.toFlowPosition(this.mouseCursorPosition))
            : { x: 0, y: 0 };

        const isFileNodeBlocked = (node: NodeModel): boolean => this.flowReadOnly.needsFilesRead(node.type);
        const isTriggerBlocked = (node: NodeModel): boolean =>
            !isFileNodeBlocked(node) && this.flowReadOnly.isNodeTypeReadOnly(node.type);
        // A pasted Human approval node is a new one: its approvers need Flows:Use and Members:Read.
        const isHumanApprovalBlocked = (node: NodeModel): boolean =>
            !isFileNodeBlocked(node) && !isTriggerBlocked(node) && !this.flowReadOnly.canCreateNodeType(node.type);
        const isSecretCodeBlocked = (node: NodeModel): boolean =>
            this.flowReadOnly.isSecretCodeLocked(codeSecretIds(node));
        const { skippedNodeCount } = this.insertNodes(
            clipboardData,
            pastePosition,
            (node) =>
                !isFileNodeBlocked(node) &&
                !isTriggerBlocked(node) &&
                !isHumanApprovalBlocked(node) &&
                !isSecretCodeBlocked(node)
        );
        if (skippedNodeCount > 0) {
            const fileNodeCount = clipboardData.nodes.filter(isFileNodeBlocked).length;
            const triggerCount = clipboardData.nodes.filter(isTriggerBlocked).length;
            const humanApprovalCount = clipboardData.nodes.filter(isHumanApprovalBlocked).length;
            const secretCodeCount = skippedNodeCount - triggerCount - fileNodeCount - humanApprovalCount;
            const reasons = [
                triggerCount > 0
                    ? `${triggerCount} trigger node${triggerCount > 1 ? 's were' : ' was'} not pasted. ${TRIGGER_NODES_NEED_USE_MESSAGE}`
                    : null,
                humanApprovalCount > 0
                    ? `${humanApprovalCount} Human approval node${humanApprovalCount > 1 ? 's were' : ' was'} not pasted. ${this.flowReadOnly.humanApprovalNodesBlockedMessage()}`
                    : null,
                fileNodeCount > 0
                    ? `${fileNodeCount} node${fileNodeCount > 1 ? 's were' : ' was'} not pasted. ${FILE_NODES_NEED_FILES_READ_MESSAGE}`
                    : null,
                secretCodeCount > 0
                    ? `${secretCodeCount} node${secretCodeCount > 1 ? 's were' : ' was'} not pasted. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`
                    : null,
            ];
            this.toastService.warning(reasons.filter(Boolean).join(' '), 6000, 'bottom-right');
        }
    }

    public onUndo(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        if (this.isEditingLocked() || this.isNodeDeletionLocked()) {
            return;
        }

        this.arrangeAnimator.markUnarranged();
        this.undoRedoService.onUndo();
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    public onRedo(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        if (this.isEditingLocked() || this.isNodeDeletionLocked()) {
            return;
        }

        this.arrangeAnimator.markUnarranged();
        this.undoRedoService.onRedo();
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    protected onUndoRedoPerformed(): void {
        this.arrangeAnimator.markUnarranged();
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    public onDelete(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        this.arrangeAnimator.markUnarranged();
        if (this.isEditingLocked() || this.isNodeDeletionLocked()) {
            return;
        }

        const selections: ICurrentSelection = this.fFlowComponent.getSelection();
        this.deleteSelections(selections);
    }

    public onDeleteNode(node: NodeModel): void {
        if (this.isEditingLocked() || this.isNodeDeletionLocked()) {
            return;
        }
        this.arrangeAnimator.markUnarranged();
        this.deleteSelections({
            fNodeIds: [node.id],
            fGroupIds: [],
            fConnectionIds: [],
        });
    }

    public onUnpackSubflow(node: NodeModel): void {
        this.unpackSubflow.emit(node.id);
    }

    public onDeleteConnection(event: MouseEvent, connectionId: string): void {
        this.arrangeAnimator.markUnarranged();
        event.preventDefault();
        event.stopPropagation();

        if (this.isEditingLocked()) {
            return;
        }

        this.deleteSelections({
            fNodeIds: [],
            fGroupIds: [],
            fConnectionIds: [connectionId],
        });
    }

    protected onWaypointsChanged(connectionId: string, waypoints: IPoint[]): void {
        this.routingOrchestrator.onWaypointsChanged(connectionId, waypoints);
    }

    public onNodeDroppedFromPanel(event: FCreateNodeEvent): void {
        if (this.flowReadOnly.isReadOnly()) {
            return;
        }
        this.arrangeAnimator.markUnarranged();
        if (!event.data || typeof event.data !== 'object') {
            return;
        }
        if (!this.flowReadOnly.canCreateNodeType((event.data as NodeModel).type)) {
            this.flowReadOnly.notifyNodeCreationBlocked((event.data as NodeModel).type);
            return;
        }

        const normalizedNode = normalizeTableNodeSize(event.data as NodeModel);

        const updatedNode: NodeModel = {
            ...normalizedNode,
            position: findNearestFreePosition(
                {
                    x: this.snapToGrid(event.rect.x),
                    y: this.snapToGrid(event.rect.y),
                },
                getCollisionBounds(normalizedNode),
                this.flowService.nodes()
            ),
        };
        this.flowService.updateNode(updatedNode);

        setTimeout(() => {
            this.routingOrchestrator.rerouteSegmentConnections();
            this.cd.detectChanges();
            this.fFlowComponent?.redraw();
        }, 0);
    }

    public onContextMenu(event: MouseEvent): void {
        event.preventDefault();
        if (this.flowReadOnly.isReadOnly()) return;
        this.contextMenuPosition.set({ x: event.clientX, y: event.clientY });
        this.showContextMenu.set(true);
    }

    public onCloseContextMenu(): void {
        this.showContextMenu.set(false);
    }

    public onAddNodeFromContextMenu(event: CreateNodeRequest): void {
        this.showContextMenu.set(false);

        if (this.flowReadOnly.isReadOnly() || this.isDialogOpen()) {
            return;
        }

        if (event.type === NodeType.NOTE && event.areaSelection) {
            this.noteInteraction.startAreaDraw();
            return;
        }

        this.addNodeAt(event, this.contextMenuPosition());
    }

    public onOpenNodePanel(node: NodeModel): void {
        if (this.selectionManager.multiSelectActive()) {
            const current = this.fFlowComponent.getSelection();
            const alreadySelected = current.fNodeIds.includes(node.id);
            const newNodeIds = alreadySelected
                ? current.fNodeIds.filter((id) => id !== node.id)
                : [...current.fNodeIds, node.id];
            this.selectionManager.selectedNodeIds.set(newNodeIds);
            this.fFlowComponent.select(newNodeIds, current.fConnectionIds);
            return;
        }

        if (this.sidePanelService.selectedNodeId() === node.id) {
            return;
        }

        if (node.type === NodeType.NOTE) {
            this.openNoteDialog(node as GraphNoteModel);
        } else if (node.type === NodeType.START) {
            const startNode = node as StartNodeModel;
            const data: DomainDialogData = {
                initialData: startNode.data?.initialState || {},
                authorship: this.nodeAuthorshipStore.authorshipOf(startNode),
                variablesDiff: this.startVariablesDiff(startNode.id),
            };

            const dialogRef = this.dialog.open(DomainDialogComponent, {
                disableClose: true,
                width: '1000px',
                height: '800px',
                maxWidth: '90vw',
                maxHeight: '90vh',
                panelClass: 'domain-dialog-panel',
                backdropClass: 'domain-dialog-backdrop',
                data,
                // This editor's injector: the dialog then sees this editor's read-only state.
                injector: this.injector,
            });

            dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result: unknown) => {
                if (this.flowReadOnly.isReadOnly()) return;
                if (result !== null && typeof result === 'object' && result !== undefined) {
                    this.updateStartNodeInitialState(result as Record<string, unknown>);
                }
            });
        } else {
            void this.sidePanelService.trySelectNode(node);
        }
    }

    private openNoteDialog(noteNode: GraphNoteModel): void {
        const data: NoteEditDialogData = {
            node: noteNode,
            authorship: this.nodeAuthorshipStore.authorshipOf(noteNode),
            readonly: this.flowReadOnly.isReadOnly(),
        };
        const dialogRef = this.dialog.open(NoteEditDialogComponent, largeDialogShellConfig({ data }));

        dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result: unknown) => {
            if (
                result !== null &&
                typeof result === 'object' &&
                'content' in result &&
                typeof (result as { content?: unknown }).content !== 'undefined'
            ) {
                const content = (result as { content?: unknown }).content;
                if (typeof content !== 'string') return;

                const updatedNode: GraphNoteModel = {
                    ...noteNode,
                    data: {
                        ...noteNode.data,
                        content,
                    },
                };

                this.flowService.updateNode(updatedNode);
                this.cd.detectChanges();
            }
        });
    }

    /** Double-clicking the note body opens the note edit dialog (readonly when the flow is readonly). */
    public onNoteDoubleClick(node: NodeModel): void {
        if (node.type !== NodeType.NOTE) return;
        this.openNoteDialog(node as GraphNoteModel);
    }

    /** "Reselect area" button on a note: enters draw mode to replace the note's linked region. */
    public onReselectNoteArea(node: NodeModel): void {
        if (this.flowReadOnly.isReadOnly()) return;
        if (node.type !== NodeType.NOTE) return;
        this.noteInteraction.startAreaDraw(node.id);
    }

    public onRegionResizeStart(event: PointerEvent, direction: string): void {
        this.noteInteraction.onRegionResizeStart(event, direction, this.fFlowComponent);
    }

    public onNodePanelSaved(updatedNode: NodeModel): void {
        this.applyNodePanelUpdate(updatedNode, true);
    }

    public onNodePanelAutosaved(updatedNode: NodeModel): void {
        this.applyNodePanelUpdate(updatedNode, false);
    }

    public commitSidePanelToFlow(): boolean {
        // A panel that may not change its node (a trigger node without Flows:Use) has nothing to commit.
        if (!this.nodePanelShell?.hasPanelInstance() || this.nodePanelShell.isNodeReadOnly()) {
            return true;
        }
        // Use the validation-aware capture. Most panels (e.g. the task node panel) always
        // get a node back here — even when their form is invalid — so their own invalid
        // state can be reported by a flow-wide validation + blocking toast further down
        // the save pipeline instead of a hard client-side abort. A panel with its own hard
        // client-side validation that must never reach the backend (e.g. the
        // schedule-trigger panel's date/timezone checks) can override
        // `captureForValidation()` to return `null` on failure — which aborts the entire
        // save right here (no request sent), matching this panel's pre-existing behavior.
        const updatedNode = this.nodePanelShell.captureCurrentNodeStateForSave();
        if (updatedNode === null) {
            return false;
        }
        // Skip the writeback if the captured node was removed from the flow
        // (e.g. during DT→CDT conversion the old panel instance lingers briefly
        //  before the outlet swaps to the newly-selected node's panel).
        if (this.flowService.nodes().some((n) => n.id === updatedNode.id)) {
            this.flowService.updateNode(updatedNode);
        }
        return true;
    }

    public emitSave(): void {
        if (this.flowReadOnly.isReadOnly()) return;
        if (!this.commitSidePanelToFlow()) return;
        this.save.emit(this.flowService.getFlowState());
    }

    public onNodeSizeChanged(event: { width: number; height: number }, node: NodeModel): void {
        if (this.isNodeReadOnly(node)) {
            this.revertNodeLayout(node);
            return;
        }
        this.undoRedoService.stateChanged();

        const updatedNode = {
            ...node,
            size: {
                width: event.width,
                height: event.height,
            },
        };

        this.flowService.updateNode(updatedNode);
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    public onDragStarted(event: FDragStartedEvent): void {
        this.isDragging = true;
        this.draggingElements.clear();

        const dragData = event.fData as { fNodeIds?: string[]; fConnectionId?: string } | undefined;
        this.reassignHandler.recordDragStart(dragData?.fConnectionId);
        if (dragData?.fNodeIds) {
            dragData.fNodeIds.forEach((id: string) => this.draggingElements.add(id));
        }

        // Panning also starts a drag; in read-only nothing can change, so there is no state to record.
        if (!this.flowReadOnly.isReadOnly()) {
            this.undoRedoService.stateChanged();
        }

        // Router waypoints go stale as soon as a node moves: drop them on the dragged nodes' wires so
        // the 'orthogonal' builder's fallback follows the drag live. Drag end routes them again.
        const staleConnections = this.flowService
            .connections()
            .filter(
                (conn) =>
                    !conn.userAdjustedWaypoints &&
                    !!conn.waypoints?.length &&
                    (this.draggingElements.has(conn.sourceNodeId) || this.draggingElements.has(conn.targetNodeId))
            );
        if (staleConnections.length > 0) {
            staleConnections.forEach((conn) => this.flowService.updateConnectionWaypoints(conn.id, []));
            // Foblex redraws from the waypoints input on the next pointer move; it must be [] by then.
            this.cd.detectChanges();
        }
    }

    public onDragEnded(): void {
        if (this.draggedNodeIds.size === 1 && !this.flowReadOnly.isReadOnly()) {
            const draggedNodeId = [...this.draggedNodeIds][0];
            const connections = this.flowService.connections();
            const isUnconnected = !connections.some(
                (conn) => conn.sourceNodeId === draggedNodeId || conn.targetNodeId === draggedNodeId
            );
            if (isUnconnected) {
                const nodes = this.flowService.nodes();
                const node = nodes.find((n) => n.id === draggedNodeId);
                if (node && node.type !== NodeType.NOTE) {
                    const nodesById = new Map(nodes.map((n) => [n.id, n]));
                    const hit = findConnectionUnderNode(node, connections, nodesById);
                    if (hit) {
                        const result = buildInsertionConnections(node, hit);
                        if (result) {
                            this.flowService.removeConnection(result.connectionToRemove.id);
                            this.flowService.addConnection(result.newConnections[0]);
                            this.flowService.addConnection(result.newConnections[1]);
                        }
                    }
                }
            }
        }

        const autoAlignedNodeIds = new Set<string>();

        for (const id of this.draggedNodeIds) {
            const currentNodes = this.flowService.nodes();
            const current = currentNodes.find((n) => n.id === id);
            if (!current) continue;

            const otherNodes = currentNodes.filter((n) => n.id !== id);

            // Part 1: exact bounds vertically; horizontally padded by MIN_HORIZONTAL_NODE_GAP so a
            // connection arrow always has room. Node creation/paste are unaffected — they still
            // go through getCollisionBounds() elsewhere.
            const draggedBounds = this.getHorizontallyPaddedBounds(current);
            let resolvedPosition = findNearestFreePosition(current.position, draggedBounds, otherNodes, getExactBounds);

            // Part 2: magnetic snap to a connected Decision Table (plain or Classification) row.
            // Only the y axis is ever touched, and only within the snap threshold; a snap that
            // would reintroduce an overlap is discarded in favor of the resolved drop position.
            const snappedY = computeRowSnapY(current, resolvedPosition, currentNodes, this.flowService.connections());
            if (snappedY !== null) {
                const snappedPosition = { x: resolvedPosition.x, y: snappedY };
                if (!hasCollision(snappedPosition, draggedBounds, otherNodes, getExactBounds)) {
                    resolvedPosition = snappedPosition;
                }
            }

            if (resolvedPosition.x !== current.position.x || resolvedPosition.y !== current.position.y) {
                this.flowService.updateNode({ ...current, position: resolvedPosition });
                autoAlignedNodeIds.add(id);
            }
        }

        this.draggedNodeIds.clear();

        setTimeout(() => {
            this.isDragging = false;
            this.draggingElements.clear();

            if (autoAlignedNodeIds.size > 0) {
                this.syncAfterAutoAlign(autoAlignedNodeIds);
            } else {
                this.routingOrchestrator.rerouteSegmentConnections();
                this.cd.detectChanges();
                this.fFlowComponent?.redraw();
            }
        }, 100);
    }

    private getHorizontallyPaddedBounds(node: NodeModel): CollisionBounds {
        const bounds = getExactBounds(node);
        return {
            ...bounds,
            width: bounds.width + 2 * this.MIN_HORIZONTAL_NODE_GAP,
            offsetX: bounds.offsetX - this.MIN_HORIZONTAL_NODE_GAP,
        };
    }

    public onNodePositionChanged(newPos: IPoint, node: NodeModel): void {
        // Dragging is disabled on such a node, but a drag of a selection still carries it along.
        if (this.isNodeReadOnly(node)) {
            this.revertNodeLayout(node);
            this.flowReadOnly.notifyNodeTypeBlocked(node.type);
            return;
        }
        this.arrangeAnimator.markUnarranged();
        this.draggedNodeIds.add(node.id);

        if (!this.isDragging || !this.draggingElements.has(node.id)) {
            this.undoRedoService.stateChanged();
        }

        const updatedNode = {
            ...node,
            position: {
                x: this.snapToGrid(newPos.x),
                y: this.snapToGrid(newPos.y),
            },
        };

        this.flowService.updateNode(updatedNode);
    }

    // Like the Decision Tree search: a zoomed-out canvas comes back to 100% around the node, otherwise it only centres.
    public onZoomInNode(node: NodeModel): void {
        if (this.fCanvasComponent.getScale() < 1) {
            this.fCanvasComponent.resetScaleAndCenterGroupOrNode(node.id, true);
        } else {
            this.fCanvasComponent.centerGroupOrNode(node.id, true);
        }
    }

    public onNodeDoubleClickAndZoom(data: { node: NodeModel; event: MouseEvent }): void {
        const position = {
            x: data.node.position.x,
            y: data.node.position.y,
        };

        this.fCanvasComponent.centerGroupOrNode(data.node.id, false);
        this.fZoomDirective.setZoom(position, 1, EFZoomDirection.ZOOM_IN, true);
    }

    public onSmartRoutingToggle(value: boolean): void {
        this.smartRoutingEnabled.set(value);
    }

    /**
     * The Unused nodes bar closed with the focus on it; Flow settings, where it is switched on, takes the focus. An
     * example has no Flow settings: Domain, the first toolbar button, takes it there (the canvas cannot be focused).
     */
    protected onUnusedNodesBarDismissed(): void {
        (this.settingsButton() ?? this.domainButton()).nativeElement.focus();
    }

    protected openSettings(): void {
        this.dialog.open(FlowSettingsPanelComponent, dialogShellConfig({ injector: this.injector }));
    }

    public updateMouseTrackerPosition(event: IPoint): void {
        this.mouseCursorPosition = event;
    }

    protected onAutoArrangeClick(): void {
        if (this.isAutoArrangeDisabled()) return;
        this.onAutoArrange();
    }

    public onAutoArrange(): void {
        this.arrangeAnimator.autoArrange({
            detectChanges: () => this.cd.detectChanges(),
            redraw: () => this.fFlowComponent?.redraw(),
            fitToScreen: (padding, animate) => this.fCanvasComponent.fitToScreen(padding, animate),
        });
    }

    public onDomainClick(): void {
        const startNode = this.startNode();
        const data: DomainDialogData = {
            initialData: this.flowService.startNodeInitialState(),
            authorship: this.startNodeAuthorship(startNode),
            variablesDiff: startNode ? this.startVariablesDiff(startNode.id) : null,
        };

        const dialogRef = this.dialog.open(DomainDialogComponent, {
            width: '1000px',
            height: '800px',
            maxWidth: '90vw',
            maxHeight: '90vh',
            panelClass: 'domain-dialog-panel',
            backdropClass: 'domain-dialog-backdrop',
            data,
            injector: this.injector,
        });

        dialogRef.closed.pipe(takeUntilDestroyed(this.destroyRef)).subscribe((result: unknown) => {
            if (this.flowReadOnly.isReadOnly()) return;
            if (result !== null && typeof result === 'object' && result !== undefined) {
                this.updateStartNodeInitialState(result as Record<string, unknown>);
            }
        });
    }

    public onFlowPointerDown(event: PointerEvent): void {
        if (this.noteInteraction.handlePointerDown(event, this.fFlowComponent)) return;
        this.selectionManager.recordPointerDown(event);
    }

    public onFlowPointerMove(event: PointerEvent): void {
        this.noteInteraction.handlePointerMove(event, this.fFlowComponent);
    }

    public onFlowPointerUp(event: PointerEvent): void {
        const wasDrawing = this.noteInteraction.isDrawActive();
        const snapToGrid = (v: number): number => this.snapToGrid(v);
        const noteNode = this.noteInteraction.handlePointerUp(event, this.fFlowComponent, snapToGrid);
        if (noteNode) {
            if (this.flowReadOnly.isReadOnly() || this.isDialogOpen()) return;
            setTimeout(() => {
                this.routingOrchestrator.rerouteSegmentConnections();
                this.selectionManager.selectedNodeIds.set([noteNode.id]);
                this.fFlowComponent.select([noteNode.id], []);
                this.cd.detectChanges();
                this.fFlowComponent?.redraw();
                this.openNoteDialog(noteNode);
            }, 0);
            return;
        }
        if (wasDrawing) return;
        this.selectionManager.recordPointerUp(event);
    }

    protected resetReassignHighlight(): void {
        this.reassignHandler.resetHighlight();
    }

    public onFlowClick(event: MouseEvent): void {
        if (this.noteInteraction.isDrawActive()) {
            return;
        }
        if (this.noteInteraction.suppressNextClick) {
            this.noteInteraction.suppressNextClick = false;
            return;
        }
        this.showContextMenu.set(false);
        const wasMultiSelect = this.selectionManager.multiSelectActive();
        this.selectionManager.handleFlowClick(event, this.isDragging);
        if (wasMultiSelect && !this.selectionManager.multiSelectActive()) {
            this.fFlowComponent.select([], []);
        }
    }

    public onEscapeKey(): void {
        if (this.noteInteraction.isDrawActive()) {
            this.noteInteraction.cancelDraw();
            return;
        }
        if (this.selectionManager.escapeSelection()) {
            this.fFlowComponent.select([], []);
        }
    }

    public onToggleMultiSelect(): void {
        const wasActive = this.selectionManager.multiSelectActive();
        this.selectionManager.toggleMultiSelect();
        if (wasActive) {
            this.fFlowComponent.select([], []);
        }
    }

    public onSelectionChange(event: { nodeIds: string[] }): void {
        this.selectionManager.handleSelectionChange(event, this.mouseCursorPosition, {
            getPositionInFlow: (point) =>
                this.fFlowComponent.getPositionInFlow(PointExtensions.initialize(point.x, point.y)),
            selectInFlow: (nodeIds, connectionIds) => this.fFlowComponent.select(nodeIds, connectionIds),
            getSelectedConnectionIds: () => new Set(this.fFlowComponent.getSelection().fConnectionIds),
        });
    }

    protected onExtractToSubflow(): void {
        const ids = this.selectionManager.extractableSelectedNodeIds();
        if (ids.size === 0) return;
        // Extracting creates the nodes again in the new subflow.
        const blockedNode = this.flowService
            .nodes()
            .find((node) => ids.has(node.id) && !this.flowReadOnly.canCreateNodeType(node.type));
        if (blockedNode) {
            this.flowReadOnly.notifyNodeCreationBlocked(blockedNode.type);
            return;
        }
        this.extractToSubflow.emit(ids);
    }

    public onExportSelectedAsJson(): void {
        this.importExportHandler.onExportSelectedAsJson(this.currentFlowId, this.hasUnsavedChanges);
    }

    public onExportSelectedAsCsv(): void {
        this.importExportHandler.onExportSelectedAsCsv(this.hasUnsavedChanges);
    }

    public onExportAllAsJson(): void {
        this.importExportHandler.onExportAllAsJson(this.currentFlowId, this.hasUnsavedChanges);
    }

    public onImportNodes(): void {
        if (this.flowReadOnly.isReadOnly()) {
            this.flowReadOnly.notifyBlocked();
            return;
        }
        const flowId = this.currentFlowId;
        if (flowId === null || this.isEditingLocked()) return;
        this.importExportHandler.onImportNodes(flowId, (content) => this.insertImportedNodes(content, flowId));
    }

    public onOpenShortcuts(anchorEl: HTMLElement): void {
        this.openShortcuts.emit(anchorEl.getBoundingClientRect());
    }

    /**
     * A copy from a diff canvas is a copy of the version: no edge a restore removes, and tables at their
     * version size (the diff canvas grows them by the rows of the routes a restore removes).
     */
    private keepVersionPartOfClipboard(): void {
        const copied = this.clipboardService.getClipboardData();
        if (!copied) return;
        this.clipboardService.setClipboardData({
            ...copied,
            nodes: copied.nodes.map((node) => normalizeTableNodeSize(node)),
            connections: copied.connections.filter(
                (connection) => this.flowDiffState.connectionStatus(connection.id) !== 'deleted'
            ),
        });
    }

    /**
     * Adds `data` as new, unsaved nodes at `position` (see `ClipboardService.pasteData`), moves each one
     * off any node it would overlap, and selects them. Shared by paste and partial import.
     */
    private insertNodes(data: ClipboardData, position: IPoint, canInsert: (node: NodeModel) => boolean): PasteResult {
        // Recorded before the insert changes the flow, and only when it will change it.
        if (data.nodes.some(canInsert)) {
            this.undoRedoService.stateChanged();
        }
        const result = this.clipboardService.pasteData(data, position, canInsert);
        const { newNodes, newConnections } = result;
        const placedNodes: NodeModel[] = [];
        const existingBeforePaste = this.flowService.nodes().filter((n) => !newNodes.some((p) => p.id === n.id));

        for (const node of newNodes) {
            const safePosition = findNearestFreePosition(snapPointToGrid(node.position), getCollisionBounds(node), [
                ...existingBeforePaste,
                ...placedNodes,
            ]);

            const updatedNode = { ...node, position: safePosition };
            this.flowService.updateNode(updatedNode);
            placedNodes.push(updatedNode);
        }

        const newNodeIds = newNodes.map((node) => node.id);
        const newConnectionIds = newConnections.map((conn) => conn.id);

        setTimeout(() => {
            this.routingOrchestrator.rerouteSegmentConnections();
            this.fFlowComponent.select(newNodeIds, newConnectionIds);
            this.cd.detectChanges();
            this.fFlowComponent?.redraw();
        }, 0);

        return result;
    }

    /**
     * Adds a partial import's nodes as unsaved ones, like a paste, to the right of the existing nodes.
     * Returns false, adding nothing, when the editor can no longer take them.
     */
    private insertImportedNodes(content: GraphContentDto, flowId: number): boolean {
        // The response can arrive after the editor was locked (read-only, a save started, a dialog opened).
        if (this.isEditingLocked() || flowId !== this.currentFlowId) return false;

        const imported = buildImportedFlowModel(content, flowId);
        if (imported.nodes.length === 0) return true;

        const existingNodes = this.flowService.nodes();
        const position =
            existingNodes.length > 0
                ? snapPointToGrid({
                      x: Math.max(...existingNodes.map((node) => node.position.x + node.size.width)) + IMPORT_GAP_PX,
                      y: Math.min(...existingNodes.map((node) => node.position.y)),
                  })
                : { x: 0, y: 0 };

        this.arrangeAnimator.markUnarranged();
        this.insertNodes(
            {
                nodes: imported.nodes,
                connections: imported.connections,
                boundingBox: {
                    minX: Math.min(...imported.nodes.map((node) => node.position.x)),
                    minY: Math.min(...imported.nodes.map((node) => node.position.y)),
                },
            },
            position,
            (node) => !this.flowReadOnly.needsFilesRead(node.type)
        );
        setTimeout(() => this.fCanvasComponent.fitToScreen({ x: 200, y: 100 }, false), 0);

        const skippedFileNodeCount = imported.nodes.filter((node) =>
            this.flowReadOnly.needsFilesRead(node.type)
        ).length;
        if (skippedFileNodeCount > 0) {
            this.toastService.warning(
                `${skippedFileNodeCount} node${skippedFileNodeCount > 1 ? 's were' : ' was'} not imported. ${FILE_NODES_NEED_FILES_READ_MESSAGE}`,
                6000,
                'bottom-right'
            );
        }

        // An import never carries a subgraph's target flow, so its subgraph nodes come in blocked.
        const blockedCount = imported.nodes.filter((node) => node.type === NodeType.SUBGRAPH && node.isBlocked).length;
        if (blockedCount > 0) {
            this.toastService.warning(
                `${blockedCount} subgraph node(s) reference missing flows and were blocked.`,
                6000,
                'bottom-right'
            );
        }
        return true;
    }

    private applyIncomingFlowState(flowState: FlowModel): void {
        // A diff canvas already has its final ports: a node on both sides carries the ports of both, and
        // normalizing would drop the ones only the current canvas has (with the edges drawn to them).
        const normalizedFlowState = this.flowDiffState.isActive() ? flowState : normalizeFlowPorts(flowState);
        this.flowService.setFlow(normalizedFlowState);
        // A loaded flow starts a new history: its saved hand-edited wires must not count as flipped.
        this.routingOrchestrator.clearBackwardClassification();
        this.routingOrchestrator.rerouteSegmentConnections();
    }

    private addNodeAt(request: CreateNodeRequest, clientPoint: IPoint | null): void {
        if (!this.flowReadOnly.canCreateNodeType(request.type)) {
            this.flowReadOnly.notifyNodeCreationBlocked(request.type);
            return;
        }

        if (request.type === NodeType.END && this.flowService.hasEndNode()) {
            this.toastService.warning('Only one End node is allowed', 4000, 'bottom-right');
            return;
        }

        // The drop point is taken now: the canvas may pan while a node type waits for the data it starts with.
        const screenPoint = clientPoint ?? this.canvasCenter();
        const position = this.fFlowComponent.getPositionInFlow(
            PointExtensions.initialize(screenPoint.x, screenPoint.y)
        );
        this.nodeFactory
            .whenReadyToCreate(request.type)
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((defaults) => this.addCreatedNode(request, position, defaults));
    }

    private addCreatedNode(request: CreateNodeRequest, position: IPoint, defaults: NodeCreationDefaults): void {
        // The canvas may have turned read-only (e.g. a version preview) while the node waited.
        if (!this.flowReadOnly.canCreateNodeType(request.type)) return;

        this.arrangeAnimator.markUnarranged();
        this.undoRedoService.stateChanged();

        const overrides = request.overrides ?? {};
        const noteOverrides =
            request.type === NodeType.NOTE
                ? this.buildNoteCreationOverrides(overrides as Partial<GraphNoteModel>)
                : overrides;

        const newNode = this.nodeFactory.createNode(request.type, { ...noteOverrides, position }, defaults);
        const safePosition = findNearestFreePosition(
            { x: this.snapToGrid(position.x), y: this.snapToGrid(position.y) },
            getCollisionBounds(newNode),
            this.flowService.nodes()
        );
        this.flowService.addNode({ ...newNode, position: safePosition });

        setTimeout(() => {
            this.routingOrchestrator.rerouteSegmentConnections();
            this.cd.detectChanges();
            this.fFlowComponent?.redraw();
        }, 0);
    }

    /** Merges user-derived default colour into note creation overrides. */
    private buildNoteCreationOverrides(overrides: Partial<GraphNoteModel>): Partial<GraphNoteModel> {
        return this.noteInteraction.buildNoteCreationOverrides(overrides);
    }

    private canvasCenter(): IPoint {
        const rect = this.flowHost().nativeElement.getBoundingClientRect();
        return { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 };
    }

    private isDialogOpen(): boolean {
        return this.dialog.openDialogs.length > 0;
    }

    // Editing is locked while a dialog is open, a full graph save is in flight, or the editor is read-only.
    // (Saving lock fixes edits made mid-save being discarded when the response is applied.)
    private isEditingLocked(): boolean {
        return this.isDialogOpen() || this.isSaving || this.flowReadOnly.isReadOnly();
    }

    // Narrower than `isEditingLocked` — just deletion. True while the Create Flow tour has asked for the Python node
    // to stay put (steps `open-node-settings` through `connect-nodes` all reference it); blocking all editing for
    // eight steps would also freeze copy / paste / save / undo, which the tour never asked to freeze.
    private isNodeDeletionLocked(): boolean {
        return this.tourActionsRef?.nodeDeletionLocked() ?? false;
    }

    // Reads the tour's editor-chrome lock. Template binds this to `[data-editor-chrome-lock]` on the six buttons the
    // `connect-nodes` step must keep inert: Domain, Keyboard shortcuts, Extract to Subflow, Export & Import nodes,
    // Add files, Flow settings.
    protected isEditorChromeLocked(): boolean {
        return this.tourActionsRef?.editorChromeLocked() ?? false;
    }

    private updateStartNodeInitialState(newState: Record<string, unknown>): void {
        const startNode = this.flowService.nodes().find((node) => node.type === NodeType.START) as
            | StartNodeModel
            | undefined;

        if (startNode) {
            const updatedStartNode: StartNodeModel = {
                ...startNode,
                data: {
                    ...startNode.data,
                    initialState: newState,
                },
            };

            this.flowService.updateNode(updatedStartNode);
        } else {
            this.toastService.error('Start node not found');
        }
    }

    private startNode(): NodeModel | undefined {
        return this.flowService.nodes().find((node) => node.type === NodeType.START);
    }

    /** The toolbar's Domain window edits the Start node's variables, so its footer credits the Start node. */
    private startNodeAuthorship(startNode: NodeModel | undefined): AuthorshipDetailsSource {
        // No Start node: nobody to credit, shown as dashes like a node that is not saved yet.
        return this.nodeAuthorshipStore.authorshipOf(startNode ?? { type: NodeType.START, backendId: null });
    }

    /**
     * Changes tab of a version preview: the Start node's variables on the canvas and in the version, as the Domain
     * window shows them as a diff; `null` anywhere else, or when a restore leaves them as they are.
     */
    private startVariablesDiff(startNodeId: string): CodeChange | null {
        return jsonChangeFor(this.flowDiffState.nodeDiff(startNodeId), 'variables');
    }

    protected onIssueClick({ path }: Issue): void {
        const node = this.flowService.nodes().find((candidate) => candidate.id === path);
        if (!node) return;
        this.flowIssues.isPanelOpen.set(false);
        this.onZoomInNode(node);
        if (node.type !== NodeType.START) void this.sidePanelService.trySelectNode(node);
    }

    public openNodePanel(nodeId: string): void {
        this.sidePanelService.setSelectedNodeId(nodeId);
        afterNextRender(() => this.nodePanelShell?.expandPanel(), { injector: this.injector });
    }

    /**
     * Selects the node with this uuid as a click on it does (its panel opens) and centres it in the canvas the panel
     * leaves visible, at the current zoom. Nothing happens when no node has the uuid.
     */
    public focusNodeByUuid(nodeUuid: string): void {
        const node = this.flowService.nodes().find((candidate) => candidate.nodeUuid === nodeUuid);
        if (!node) return;
        // In multi-select a click would add the node to the selection; this one selects it alone.
        this.clearCanvasSelection();
        this.selectionManager.selectedNodeIds.set([node.id]);
        this.fFlowComponent?.select([node.id], []);
        this.onOpenNodePanel(node);
        // After the panel is drawn: it covers the right of the canvas.
        afterNextRender(() => this.centerNodeInVisibleCanvas(node), { injector: this.injector });
    }

    /**
     * Foblex's `centerGroupOrNode` centres in the whole canvas, under the side panel. The zoom stays, unless the node
     * is too big to show whole at it: then it zooms out just enough, but never below FOCUS_MIN_ZOOM.
     */
    private centerNodeInVisibleCanvas(node: NodeModel): void {
        const view = this.visibleCanvasRect();
        const currentScale = this.fCanvasComponent?.transform?.scale;
        if (currentScale === undefined || !view) return;
        const fitScale = Math.min(
            (view.right - view.left) / node.size.width,
            (view.bottom - view.top) / node.size.height
        );
        // Never zooms in; past the floor the node is centred and partly hidden rather than unreadable.
        const scale = Math.min(currentScale, Math.max(fitScale, FOCUS_MIN_ZOOM));
        const position = PointExtensions.initialize(
            (view.left + view.right) / 2 - (node.position.x + node.size.width / 2) * scale,
            (view.top + view.bottom) / 2 - (node.position.y + node.size.height / 2) * scale
        );
        this.applyViewport({ position, scale }, true);
        this.fCanvasComponent.emitCanvasChangeEvent();
    }

    // Same as Foblex's own position/scale inputs: the whole offset goes into `position`.
    private applyViewport(viewport: FlowViewport, animated = false): void {
        const transform = this.fCanvasComponent.transform;
        transform.position = { ...viewport.position };
        transform.scaledPosition = PointExtensions.initialize();
        transform.scale = viewport.scale;
        if (animated) {
            this.fCanvasComponent.redrawWithAnimation();
        } else {
            this.fCanvasComponent.redraw();
        }
    }

    private toFlowPosition(point: IPoint): IPoint {
        return this.fFlowComponent.getPositionInFlow(PointExtensions.initialize(point.x, point.y));
    }

    private deleteSelections(selections: ICurrentSelection): void {
        if (!selections || (selections.fNodeIds.length === 0 && selections.fConnectionIds.length === 0)) {
            console.warn('No items selected to delete.');
            return;
        }

        this.undoRedoService.stateChanged();

        const nodeIdsToDelete = selections.fNodeIds.filter((nodeId) => {
            const node = this.flowService.nodes().find((n) => n.id === nodeId);
            return node && node.type !== NodeType.START;
        });

        this.flowService.deleteSelections({
            fNodeIds: nodeIdsToDelete,
            fConnectionIds: selections.fConnectionIds,
        });
        this.routingOrchestrator.rerouteSegmentConnections();

        if (selections.fNodeIds.length > 0) {
            this.selectionManager.clearSelection();
            this.fFlowComponent.select([], []);
        }
    }

    private applyNodePanelUpdate(updatedNode: NodeModel, clearSelection: boolean): void {
        if (this.flowReadOnly.isNodeTypeReadOnly(updatedNode.type)) {
            return;
        }
        const normalizedNode = normalizeTableNodeSize(updatedNode);
        this.flowService.updateNode(normalizedNode);
        const movedNodeIds = this.resolveTableOverlaps(normalizedNode);

        if (clearSelection) {
            this.sidePanelService.clearSelection();
        }

        setTimeout(() => {
            this.routingOrchestrator.rerouteSegmentConnections();

            const affectedNodeIds = new Set<string>([normalizedNode.id, ...movedNodeIds]);

            for (const conn of this.flowService.connections()) {
                if (affectedNodeIds.has(conn.sourceNodeId) || affectedNodeIds.has(conn.targetNodeId)) {
                    this.routingOrchestrator.bumpConnectionRenderVersion(conn.id);
                }
            }

            this.cd.detectChanges();
        }, 0);
    }

    private resolveTableOverlaps(node: NodeModel): string[] {
        if (node.type !== NodeType.TABLE) {
            return [];
        }

        // A node this user may not change stays where it is, even if the table now overlaps it.
        const movedNodes = resolveOverlapsForNode(node.id, this.flowService.nodes()).filter(
            (movedNode) => !this.isNodeReadOnly(movedNode)
        );

        if (movedNodes.length > 0) {
            this.flowService.updateNodesInBatch(movedNodes);
        }

        return movedNodes.map((movedNode) => movedNode.id);
    }

    private snapToGrid(value: number): number {
        return Math.round(value / this.GRID_CELL_SIZE) * this.GRID_CELL_SIZE;
    }

    /**
     * Puts a node Foblex moved or resized back where the flow has it: new position and size objects
     * make Foblex take them again, while the flow's values stay as they were.
     */
    private revertNodeLayout(node: NodeModel): void {
        const current = this.flowService.nodes().find((candidate) => candidate.id === node.id);
        if (!current) return;
        this.flowService.updateNode({ ...current, position: { ...current.position }, size: { ...current.size } });
    }

    private syncAfterAutoAlign(affectedNodeIds: Set<string>): void {
        const affectedConnectionIds = this.flowService
            .connections()
            .filter(
                (connection) =>
                    affectedNodeIds.has(connection.sourceNodeId) || affectedNodeIds.has(connection.targetNodeId)
            )
            .map((connection) => connection.id);

        if (affectedConnectionIds.length === 0) {
            this.routingOrchestrator.rerouteSegmentConnections();
            this.cd.detectChanges();
            this.fFlowComponent?.redraw();
            return;
        }

        this.hiddenConnectionIds.set(new Set(affectedConnectionIds));
        this.cd.detectChanges();
        this.fFlowComponent?.redraw();

        requestAnimationFrame(() => {
            this.routingOrchestrator.rerouteSegmentConnections();

            for (const connectionId of affectedConnectionIds) {
                this.routingOrchestrator.bumpConnectionRenderVersion(connectionId);
            }

            this.hiddenConnectionIds.set(new Set<string>());
            this.cd.detectChanges();

            requestAnimationFrame(() => {
                this.fFlowComponent?.redraw();
            });
        });
    }
}
