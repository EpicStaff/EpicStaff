import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { HttpTestingController } from '@angular/common/http/testing';
import {
    Component,
    CUSTOM_ELEMENTS_SCHEMA,
    DebugElement,
    input,
    NO_ERRORS_SCHEMA,
    output,
    signal,
} from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltipModule } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import {
    FCreateConnectionEvent,
    FDragStartedEvent,
    FFlowComponent,
    FFlowModule,
    FNodeDirective,
    FReassignConnectionEvent,
    FZoomDirective,
} from '@foblex/flow';
import { ConfirmationDialogService } from '@shared/components';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, NodeType, ResourceCode, ShortcutSettings } from '@shared/models';
import { SecretsStorageService, WebhookTriggerService } from '@shared/services';
import { SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { EMPTY, of } from 'rxjs';

import { GetGraphLightRequest, GraphDto } from '../../features/flows/models/graph.model';
import { USE_PERMISSION_REQUIRED_TITLE } from '../../features/flows/services/use-permission-refusal.service';
import { PermissionRequirement, PermissionsService } from '../../services/auth/permissions.service';
import { ProfileService } from '../../services/auth/profile.service';
import { ToastService } from '../../services/notifications';
import { CDT_ROUTE_CONTINUE_COPY } from '../components/node-panels/classification-decision-table-node-panel/cdt.constants';
import { NodePanelShellComponent } from '../components/node-panels/node-panel-shell/node-panel-shell.component';
import { ScheduleTriggerNodePanelComponent } from '../components/node-panels/schedule-trigger-node-panel/schedule-trigger-node-panel.component';
import { MouseTrackerDirective } from '../core/directives/mouse-tracker.directive';
import { WaypointTooltipDirective } from '../core/directives/waypoint-tooltip.directive';
import {
    generatePortsForClassificationDecisionTableNode,
    generatePortsForDecisionTableNode,
    generatePortsForNode,
} from '../core/helpers/helpers';
import { subgraphNodeRequest } from '../core/helpers/subgraph-flows.util';
import { AgentNodeTaskWrite } from '../core/models/agent-node.model';
import { ConnectionModel } from '../core/models/connection.model';
import { ConditionGroup } from '../core/models/decision-table.model';
import { FlowModel } from '../core/models/flow.model';
import {
    AgentNodeModel,
    ClassificationDecisionTableNodeModel,
    GraphNoteModel,
    NodeModel,
    ScheduleTriggerNodeModel,
} from '../core/models/node.model';
import { PythonNode } from '../core/models/python-node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import { ClipboardService } from '../services/clipboard.service';
import { FlowService } from '../services/flow.service';
import {
    FlowReadOnlyService,
    HIDDEN_FILE_ROWS_MOVE_MESSAGE,
    HIDDEN_REFERENCES_MESSAGE,
    TRIGGER_NODES_NEED_USE_MESSAGE,
} from '../services/flow-readonly.service';
import { NodeAuthorshipStore } from '../services/node-authorship.store';
import { SavedFlowStateService } from '../services/saved-flow-state.service';
import { SidePanelService } from '../services/side-panel.service';
import { UndoRedoService } from '../services/undo-redo.service';
import { VersionPreviewNodeAuthorshipStore } from '../services/version-preview-node-authorship.store';
import { VisibleReferencesStore } from '../services/visible-references.store';
import { WebhookTriggerStatesStorageService } from '../services/webhook-trigger-states-storage.service';
import { createFlowConnection } from '../utils/connection.factory';
import { EdgeDiffStatus, FlowDiffCanvasState } from '../utils/diff';
import { buildFlowModelFromGraphDto, createStartNode } from '../utils/load';
import { mapGraphDtoToFlowModel } from '../utils/load/map-graph-dto-to-flow-model';
import { mapDecisionTableNodeToModel } from '../utils/load/nodes/decision-table-node.mapper';
import { mapPythonNodeToModel } from '../utils/load/nodes/python-node.mapper';
import {
    buildBulkSavePayload,
    buildUuidToBackendIdMap,
    clearStaleIds,
    cloneFlowState,
    getConnectionDiff,
    getNodeDiff,
    hasTriggerNodeWrites,
} from '../utils/save';
import {
    liveAgent,
    liveDecisionTable,
    liveGraph,
    liveNote,
    livePython,
    liveStart,
    liveTask,
} from '../utils/testing/live-graph.fixture';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import { FlowGraphComponent } from './flow-graph.component';

const UNKNOWN_AUTHORSHIP = { created_by: null, created_at: null, last_edited_by: null, last_edited_at: null };

const authorshipOfRow = (row: typeof liveStart | typeof liveNote) => ({
    created_by: row.created_by,
    created_at: row.created_at,
    last_edited_by: row.last_edited_by,
    last_edited_at: row.last_edited_at,
});

function noteNode(): GraphNoteModel {
    return {
        id: 'note-1',
        backendId: null,
        nodeUuid: 'node-uuid-note-1',
        type: NodeType.NOTE,
        node_name: 'Note',
        data: { content: 'hello' },
        position: { x: 200, y: 0 },
        ports: [],
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
    };
}

function scheduleTriggerNode(): ScheduleTriggerNodeModel {
    return {
        id: 'schedule-1',
        backendId: 7,
        nodeUuid: 'node-uuid-schedule-1',
        type: NodeType.SCHEDULE_TRIGGER,
        node_name: 'Schedule #1',
        data: {
            isActive: false,
            runMode: 'once',
            startDateTime: '2026-07-01T12:00:00',
            intervalEvery: null,
            intervalUnit: null,
            weekdays: [],
            endType: 'never',
            endDateTime: null,
            maxRuns: null,
            timezone: 'UTC',
            nextRunDateTime: null,
        },
        position: { x: 0, y: 400 },
        ports: [],
        size: { width: 200, height: 100 },
        input_map: {},
        output_variable_path: null,
    };
}

let usableSecretIds = new Set<number>();

/** The secrets the canvas judges pasted code by: loaded without a request, only those ids are usable. */
const usableSecretsProvider = {
    provide: SecretsStorageService,
    useValue: { getSecrets: () => of([]), canUseSecret: (id: number) => usableSecretIds.has(id) },
};

// The real template pulls in the whole Foblex canvas, which jsdom cannot lay out, so the class
// is mounted with plain stand-ins for the canvas host and its minimap. A test whose handler
// reaches the Foblex canvas replaces `fFlowComponent` with a fake for just the calls it makes.
function mount(
    isPreview: boolean,
    flowState: FlowModel,
    beforeCreate: () => void = () => undefined,
    canUpdateFlows = true,
    canRunFlows = true,
    diffState: FlowDiffCanvasState | null = null
): ComponentFixture<FlowGraphComponent> {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
            // Read-only from permissions (a Viewer, or no Flows:Use) only where a test asks for it.
            {
                provide: PermissionsService,
                useValue: {
                    can: (_resource: unknown, action: ActionCode) =>
                        action === ActionCode.Use ? canRunFlows : canUpdateFlows,
                    meets: (requirement: PermissionRequirement) =>
                        requirement.anyOf.some((action) => (action === ActionCode.Use ? canRunFlows : canUpdateFlows)),
                },
            },
            { provide: Dialog, useValue: { open: vi.fn(), openDialogs: [] } },
            usableSecretsProvider,
            // Provided by the flow page (live editor) or by FLOW_EDITOR_STATE_PROVIDERS (version preview).
            ...(isPreview
                ? [
                      VersionPreviewNodeAuthorshipStore,
                      { provide: NodeAuthorshipStore, useExisting: VersionPreviewNodeAuthorshipStore },
                  ]
                : [NodeAuthorshipStore]),
        ],
    });
    TestBed.overrideComponent(FlowGraphComponent, {
        set: {
            template: '<f-flow #flowHost><f-minimap></f-minimap></f-flow>',
            imports: [],
            schemas: [CUSTOM_ELEMENTS_SCHEMA],
        },
    });
    beforeCreate();
    const fixture = TestBed.createComponent(FlowGraphComponent);
    fixture.componentRef.setInput('flowState', flowState);
    fixture.componentRef.setInput('diffState', diffState);
    fixture.detectChanges();
    return fixture;
}

describe('FlowGraphComponent', () => {
    afterEach(() => vi.restoreAllMocks());

    describe('version preview (FLOW_EDITOR_PREVIEW = true)', () => {
        let component: FlowGraphComponent;
        let flowService: FlowService;
        let stateChanged: ReturnType<typeof vi.spyOn>;
        let dialogOpen: ReturnType<typeof vi.fn>;
        let flowBefore: FlowModel;

        beforeEach(() => {
            const fixture = mount(true, { nodes: [createStartNode(), noteNode()], connections: [] });
            component = fixture.componentInstance;
            flowService = TestBed.inject(FlowService);
            stateChanged = vi.spyOn(TestBed.inject(UndoRedoService), 'stateChanged');
            dialogOpen = (TestBed.inject(Dialog) as unknown as { open: ReturnType<typeof vi.fn> }).open;
            flowBefore = flowService.getFlowState();
        });

        afterEach(() => {
            expect(stateChanged).not.toHaveBeenCalled();
            expect(flowService.getFlowState()).toBe(flowBefore);
        });

        it('does not open the context menu or add a node from it', () => {
            const event = new MouseEvent('contextmenu');
            const preventDefault = vi.spyOn(event, 'preventDefault');

            component.onContextMenu(event);
            component.onAddNodeFromContextMenu({ type: NodeType.PYTHON });

            expect(preventDefault).toHaveBeenCalled();
            expect(component['showContextMenu']()).toBe(false);
        });

        it('does not record an undo step when a drag (pan) starts', () => {
            component.onDragStarted({ fData: { fNodeIds: ['note-1'] } } as unknown as FDragStartedEvent);
        });

        it('copies the selection (for pasting into the live flow) but does not paste', () => {
            const clipboard = TestBed.inject(ClipboardService);
            const paste = vi.spyOn(clipboard, 'paste');
            const copied = vi.fn();
            component.copied.subscribe(copied);
            component['fFlowComponent'] = {
                getSelection: () => ({ fNodeIds: ['note-1'], fGroupIds: [], fConnectionIds: [] }),
            } as unknown as FlowGraphComponent['fFlowComponent'];

            component.onCopy();
            component.onPaste();

            expect(clipboard.getClipboardData()?.nodes.map((node) => node.id)).toEqual(['note-1']);
            expect(copied).toHaveBeenCalledTimes(1);
            expect(paste).not.toHaveBeenCalled();
        });

        it('explains, instead of silently ignoring, blocked editing shortcuts (throttled)', () => {
            const info = vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);

            component.onPaste();
            component.onDelete();
            component.onUndo();
            component.onRedo();

            expect(info).toHaveBeenCalledTimes(1);
            expect(info).toHaveBeenCalledWith(expect.stringContaining('read-only'), 3000, 'bottom-right');
        });

        it('does not delete nodes or connections', () => {
            const note = flowService.nodes().find((node) => node.id === 'note-1') as NodeModel;

            component.onDelete();
            component.onDeleteNode(note);
            component.onDeleteConnection(new MouseEvent('click'), 'any-connection');
        });

        it('opens the domain dialog view-only (toolbar and Start node) and ignores its result', () => {
            dialogOpen.mockReturnValue({ closed: of({ variables: { changed: true } }) });
            const [start] = flowService.nodes();

            component.onDomainClick();
            component.onOpenNodePanel(start);

            expect(dialogOpen).toHaveBeenCalledTimes(2);
            // Opened with this editor's injector, so the dialog sees this editor's read-only state.
            for (const [, config] of dialogOpen.mock.calls) {
                expect(config.injector.get(FlowReadOnlyService).isReadOnly()).toBe(true);
                // Nothing filled this preview's own store: the footer shows dashes.
                expect(config.data.authorship).toEqual(UNKNOWN_AUTHORSHIP);
            }
        });

        it('passes the Start authorship the version recorded to the domain dialog (toolbar and Start node)', () => {
            dialogOpen.mockReturnValue({ closed: of(null) });
            const [start] = flowService.nodes();
            const recorded = {
                ...UNKNOWN_AUTHORSHIP,
                created_by: liveStart.created_by,
                created_at: liveStart.created_at,
            };
            TestBed.inject(VersionPreviewNodeAuthorshipStore).replaceFromVersion(new Map([[start.id, recorded]]));

            component.onDomainClick();
            component.onOpenNodePanel(start);

            expect(dialogOpen.mock.calls.map(([, config]) => config.data.authorship)).toEqual([recorded, recorded]);
        });

        it('opens the note dialog in readonly mode', () => {
            dialogOpen.mockReturnValue({ closed: of(null) });
            const [, note] = flowService.nodes();

            component.onOpenNodePanel(note);

            expect(dialogOpen).toHaveBeenCalledTimes(1);
            const [, config] = dialogOpen.mock.calls[0];
            expect(config.data.readonly).toBe(true);
        });

        it('ignores panel saves and a full-save request', () => {
            const save = vi.spyOn(component.save, 'emit');
            const [, note] = flowService.nodes();

            component.onNodePanelSaved({ ...note, node_name: 'changed' });
            component.onNodePanelAutosaved({ ...note, node_name: 'changed' });
            component.emitSave();

            expect(save).not.toHaveBeenCalled();
        });
    });

    describe('editable (FLOW_EDITOR_PREVIEW = false)', () => {
        it('passes the saved Start and Note authorship to their windows (Start node and toolbar Domain button)', () => {
            const start = { ...createStartNode(), backendId: liveStart.id };
            const note = { ...noteNode(), backendId: liveNote.id };
            const fixture = mount(false, { nodes: [start, note], connections: [] }, () =>
                TestBed.inject(NodeAuthorshipStore).replaceFromGraph(liveGraph)
            );
            const component = fixture.componentInstance;
            const dialogOpen = (TestBed.inject(Dialog) as unknown as { open: ReturnType<typeof vi.fn> }).open;
            dialogOpen.mockReturnValue({ closed: of(null) });

            component.onOpenNodePanel(start);
            component.onDomainClick();
            component.onOpenNodePanel(note);

            const startAuthorship = authorshipOfRow(liveStart);
            expect(dialogOpen.mock.calls.map(([, config]) => config.data.authorship)).toEqual([
                startAuthorship,
                startAuthorship,
                authorshipOfRow(liveNote),
            ]);
        });

        it('passes dashes to the window of a node that is not saved yet', () => {
            const fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] }, () =>
                TestBed.inject(NodeAuthorshipStore).replaceFromGraph(liveGraph)
            );
            const dialogOpen = (TestBed.inject(Dialog) as unknown as { open: ReturnType<typeof vi.fn> }).open;
            dialogOpen.mockReturnValue({ closed: of(null) });

            fixture.componentInstance.onOpenNodePanel(noteNode());

            expect(dialogOpen.mock.calls[0][1].data.authorship).toEqual(UNKNOWN_AUTHORSHIP);
        });

        it('opens a linked node in the side panel without expanding it', () => {
            const start = createStartNode();
            const fixture = mount(false, { nodes: [start], connections: [] });
            // The expanding entry point (used by "go to node" from restore warnings) must not run.
            const openExpanded = vi.spyOn(fixture.componentInstance, 'openNodePanel');

            fixture.componentRef.setInput('initialNodeId', start.id);
            fixture.detectChanges();

            expect(TestBed.inject(SidePanelService).selectedNodeId()).toBe(start.id);
            expect(openExpanded).not.toHaveBeenCalled();
        });

        it('does not replay an earlier full-save request when the canvas is re-created', () => {
            const emitSave = vi.spyOn(FlowGraphComponent.prototype, 'emitSave').mockImplementation(() => undefined);

            // A save requested while an earlier canvas instance was alive.
            const fixture = mount(false, { nodes: [createStartNode()], connections: [] }, () =>
                TestBed.inject(SidePanelService).requestFullSave()
            );
            TestBed.tick();
            expect(emitSave).not.toHaveBeenCalled();

            // The effect is still live for requests made after creation.
            TestBed.inject(SidePanelService).requestFullSave();
            fixture.detectChanges();
            TestBed.tick();
            expect(emitSave).toHaveBeenCalledTimes(1);
        });
    });

    describe('keyboard shortcuts', () => {
        let fixture: ComponentFixture<FlowGraphComponent>;
        let flowService: FlowService;
        const attached: HTMLElement[] = [];

        function press(init: KeyboardEventInit, target: EventTarget = window): void {
            target.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
        }

        function attachInput(): HTMLInputElement {
            const input = document.createElement('input');
            document.body.appendChild(input);
            attached.push(input);
            return input;
        }

        function renameNote(name: string): void {
            const note = flowService.nodes().find((node) => node.id === 'note-1') as NodeModel;
            flowService.updateNode({ ...note, node_name: name });
        }

        function noteName(): string | undefined {
            return flowService.nodes().find((node) => node.id === 'note-1')?.node_name;
        }

        function startMultiSelect(): void {
            fixture.componentInstance['fFlowComponent'] = {
                select: vi.fn(),
            } as unknown as FlowGraphComponent['fFlowComponent'];
            fixture.componentInstance.onToggleMultiSelect();
        }

        beforeEach(() => {
            fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] });
            flowService = TestBed.inject(FlowService);
        });

        afterEach(() => attached.splice(0).forEach((element) => element.remove()));

        it('undoes the last change on Ctrl+Z', () => {
            TestBed.inject(UndoRedoService).stateChanged();
            renameNote('Renamed');

            press({ code: 'KeyZ', key: 'z', ctrlKey: true });

            expect(noteName()).toBe('Note');
        });

        it('undoes the last change on Ctrl+Z on a German layout', () => {
            TestBed.inject(UndoRedoService).stateChanged();
            renameNote('Renamed');

            press({ code: 'KeyY', key: 'z', ctrlKey: true });

            expect(noteName()).toBe('Note');
        });

        it.each([
            ['Backspace', { code: 'Backspace', key: 'Backspace' }],
            ['Delete', { code: 'Delete', key: 'Delete' }],
            ['Ctrl+Z', { code: 'KeyZ', key: 'z', ctrlKey: true }],
        ])('leaves the selected node alone on %s typed in a text field', (_label, init) => {
            fixture.componentInstance['fFlowComponent'] = {
                getSelection: () => ({ fNodeIds: ['note-1'], fGroupIds: [], fConnectionIds: [] }),
                select: vi.fn(),
            } as unknown as FlowGraphComponent['fFlowComponent'];
            TestBed.inject(UndoRedoService).stateChanged();
            renameNote('Renamed');

            press(init, attachInput());

            expect(noteName()).toBe('Renamed');
        });

        it('ends multi-select on Escape', () => {
            startMultiSelect();

            press({ code: 'Escape', key: 'Escape' });

            expect(fixture.componentInstance.selectionManager.multiSelectActive()).toBe(false);
        });

        it('ends multi-select on Escape pressed in a text field', () => {
            startMultiSelect();

            press({ code: 'Escape', key: 'Escape' }, attachInput());

            expect(fixture.componentInstance.selectionManager.multiSelectActive()).toBe(false);
        });

        it('stops handling keys once the editor is left', () => {
            TestBed.inject(UndoRedoService).stateChanged();
            renameNote('Renamed');
            fixture.destroy();

            press({ code: 'KeyZ', key: 'z', ctrlKey: true });

            expect(noteName()).toBe('Renamed');
        });
    });

    describe('node shortcuts', () => {
        const CANVAS_RECT = { left: 0, top: 0, width: 1000, height: 800 };

        let fixture: ComponentFixture<FlowGraphComponent>;
        let flowService: FlowService;
        let nodesBefore: number;

        function setUp(
            options: {
                isPreview?: boolean;
                canUpdateFlows?: boolean;
                canRunFlows?: boolean;
                beforeCreate?: () => void;
            } = {}
        ): void {
            fixture = mount(
                options.isPreview ?? false,
                { nodes: [createStartNode(), noteNode()], connections: [] },
                options.beforeCreate,
                options.canUpdateFlows ?? true,
                options.canRunFlows ?? true
            );
            TestBed.tick();
            flowService = TestBed.inject(FlowService);
            fixture.componentInstance['fFlowComponent'] = {
                getPositionInFlow: (point: { x: number; y: number }) => point,
                redraw: () => undefined,
            } as unknown as FlowGraphComponent['fFlowComponent'];
            vi.spyOn(canvasHost(), 'getBoundingClientRect').mockReturnValue(
                DOMRect.fromRect({ x: CANVAS_RECT.left, y: CANVAS_RECT.top, ...CANVAS_RECT })
            );
            nodesBefore = flowService.nodes().length;
        }

        function canvasHost(): HTMLElement {
            return fixture.nativeElement.querySelector('f-flow');
        }

        function hoverCanvasAt(clientX: number, clientY: number, target: Element = canvasHost()): void {
            target.dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX, clientY }));
        }

        function shownToasts(): string[] {
            let messages: string[] = [];
            TestBed.inject(ToastService)
                .toasts$.subscribe((toasts) => (messages = toasts.map((toast) => toast.message)))
                .unsubscribe();
            return messages;
        }

        function leaveCanvas(): void {
            canvasHost().dispatchEvent(new PointerEvent('pointerleave'));
        }

        function press(init: KeyboardEventInit): void {
            window.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
        }

        function pressShiftA(init: KeyboardEventInit = {}): void {
            press({ code: 'KeyA', key: 'A', shiftKey: true, ...init });
        }

        function pressShiftE(): void {
            press({ code: 'KeyE', key: 'E', shiftKey: true });
        }

        function addedNodes(): NodeModel[] {
            return flowService.nodes().slice(nodesBefore);
        }

        beforeEach(() => vi.useFakeTimers());

        afterEach(() => {
            vi.runOnlyPendingTimers();
            vi.useRealTimers();
        });

        it('adds the bound node where the pointer is on the canvas', () => {
            setUp();
            hoverCanvasAt(400, 300);

            pressShiftA();

            expect(addedNodes().map((node) => [node.type, node.position])).toEqual([
                [NodeType.AGENT, { x: 400, y: 300 }],
            ]);
        });

        it('adds no trigger node for a user who may edit but not run flows, and says why', () => {
            setUp({ canRunFlows: false });
            hoverCanvasAt(400, 300);

            press({ code: 'KeyS', key: 'S', shiftKey: true });
            expect(addedNodes()).toEqual([]);
            expect(shownToasts()).toContain(TRIGGER_NODES_NEED_USE_MESSAGE);

            pressShiftA();
            expect(addedNodes().map((node) => node.type)).toEqual([NodeType.AGENT]);
        });

        it('adds the node at the canvas center once the pointer has left the canvas', () => {
            setUp();
            hoverCanvasAt(400, 300);
            leaveCanvas();

            pressShiftA();

            expect(addedNodes().map((node) => node.position)).toEqual([{ x: 500, y: 400 }]);
        });

        it('adds the node at the canvas center while the pointer is over the minimap', () => {
            setUp();
            hoverCanvasAt(400, 300);
            hoverCanvasAt(950, 750, canvasHost().querySelector('f-minimap') as Element);

            pressShiftA();

            expect(addedNodes().map((node) => node.position)).toEqual([{ x: 500, y: 400 }]);
        });

        it('adds the node by the key label on a layout where that key sits elsewhere (AZERTY Shift+A)', () => {
            setUp();
            hoverCanvasAt(400, 300);

            pressShiftA({ code: 'KeyQ' });

            expect(addedNodes().map((node) => node.type)).toEqual([NodeType.AGENT]);
        });

        it('adds one node when the key is held down', () => {
            setUp();
            hoverCanvasAt(400, 300);

            pressShiftA();
            pressShiftA({ repeat: true });
            pressShiftA({ repeat: true });

            expect(addedNodes()).toHaveLength(1);
        });

        it('removes the added node with one Ctrl+Z', () => {
            setUp();
            hoverCanvasAt(400, 300);
            pressShiftA();

            press({ code: 'KeyZ', key: 'z', ctrlKey: true });

            expect(flowService.nodes()).toHaveLength(nodesBefore);
        });

        it('adds an End node with Shift+E where the pointer is when the flow has none', () => {
            setUp();
            hoverCanvasAt(400, 300);

            pressShiftE();

            expect(addedNodes().map((node) => [node.type, node.position])).toEqual([
                [NodeType.END, { x: 400, y: 300 }],
            ]);
        });

        it('adds no second End node with Shift+E and says only one is allowed', () => {
            setUp();
            hoverCanvasAt(400, 300);
            pressShiftE();

            pressShiftE();

            expect(addedNodes().map((node) => node.type)).toEqual([NodeType.END]);
            expect(shownToasts()).toEqual(['Only one End node is allowed']);
        });

        it('removes the End node added with Shift+E with one Ctrl+Z', () => {
            setUp();
            hoverCanvasAt(400, 300);
            pressShiftE();
            expect(flowService.hasEndNode()).toBe(true);

            press({ code: 'KeyZ', key: 'z', ctrlKey: true });

            expect(flowService.nodes()).toHaveLength(nodesBefore);
            expect(flowService.hasEndNode()).toBe(false);
        });

        it.each([
            [
                'the flow is read-only for this user',
                { canUpdateFlows: false },
                'You have read-only access to this flow.',
            ],
            [
                'the canvas shows a version preview',
                { isPreview: true },
                'Preview mode is read-only. Exit preview to edit the flow',
            ],
        ])('adds nothing and says why when %s', (_label, options, message) => {
            setUp(options);
            hoverCanvasAt(400, 300);

            pressShiftA();

            expect(addedNodes()).toEqual([]);
            expect(shownToasts()).toEqual([message]);
        });

        it('adds nothing while a dialog is open', () => {
            setUp();
            (TestBed.inject(Dialog).openDialogs as unknown[]).push({});
            hoverCanvasAt(400, 300);

            pressShiftA();

            expect(addedNodes()).toEqual([]);
        });

        it('adds nothing while the node menu is open', () => {
            setUp();
            fixture.componentInstance.onContextMenu(new MouseEvent('contextmenu', { clientX: 100, clientY: 500 }));
            hoverCanvasAt(400, 300);

            pressShiftA();

            expect(addedNodes()).toEqual([]);
        });

        it('adds nothing while the flow is being saved', () => {
            setUp();
            fixture.componentRef.setInput('isSaving', true);
            fixture.detectChanges();
            hoverCanvasAt(400, 300);

            pressShiftA();

            expect(addedNodes()).toEqual([]);
        });

        it('still adds a node picked from the node menu where the menu was opened', () => {
            setUp();
            fixture.componentInstance.onContextMenu(new MouseEvent('contextmenu', { clientX: 100, clientY: 500 }));
            hoverCanvasAt(400, 300);

            fixture.componentInstance.onAddNodeFromContextMenu({ type: NodeType.PYTHON });

            expect(addedNodes().map((node) => [node.type, node.position])).toEqual([
                [NodeType.PYTHON, { x: 100, y: 500 }],
            ]);
            expect(fixture.componentInstance['showContextMenu']()).toBe(false);
        });

        describe('Subgraph shortcuts', () => {
            const CURRENT_FLOW: GetGraphLightRequest = { id: 1, uuid: 'uuid-1', name: 'This flow', description: '' };
            const BILLING: GetGraphLightRequest = {
                id: 12,
                uuid: 'uuid-12',
                name: 'Billing',
                description: 'Charges the card',
                tags: ['money'],
                label_ids: [4],
                save_version: 9,
            };
            const SUPPORT: GetGraphLightRequest = { id: 34, uuid: 'uuid-34', name: 'Support', description: '' };

            const SAVED_SHORTCUTS: ShortcutSettings = {
                overrides: {},
                custom: [
                    { action: 'node.subgraph', keys: 'Alt+Digit1', params: { flowId: BILLING.id } },
                    { action: 'node.subgraph', keys: 'Alt+Digit2', params: { flowId: SUPPORT.id } },
                    { action: 'node.subgraph', keys: 'Alt+Digit3', params: { flowId: 99 } },
                    { action: 'node.subgraph', keys: 'Alt+Digit4', params: { flowId: CURRENT_FLOW.id } },
                ],
            };

            function setUpWithShortcuts(options: { canUpdateFlows?: boolean } = {}): void {
                setUp({
                    ...options,
                    beforeCreate: () =>
                        TestBed.overrideProvider(ProfileService, {
                            useValue: {
                                shortcutSettings: signal(SAVED_SHORTCUTS),
                                updateShortcutSettings: () => EMPTY,
                            },
                        }),
                });
                fixture.componentRef.setInput('currentFlowId', CURRENT_FLOW.id);
                fixture.componentRef.setInput('availableFlows', [CURRENT_FLOW, BILLING, SUPPORT]);
                fixture.detectChanges();
            }

            function pressAltDigit(digit: number): void {
                press({ code: `Digit${digit}`, key: String(digit), altKey: true });
            }

            function addedSubgraphs(): [NodeType, unknown, { x: number; y: number }][] {
                return addedNodes().map((node) => [node.type, node.data, node.position]);
            }

            it('adds a Subgraph node for the flow of the pressed key where the pointer is, as the Flows tab does', () => {
                setUpWithShortcuts();
                hoverCanvasAt(400, 300);

                pressAltDigit(1);
                hoverCanvasAt(100, 600);
                pressAltDigit(2);

                expect(addedSubgraphs()).toEqual([
                    [
                        NodeType.SUBGRAPH,
                        {
                            id: 12,
                            uuid: 'uuid-12',
                            name: 'Billing',
                            description: 'Charges the card',
                            tags: ['money'],
                        },
                        { x: 400, y: 300 },
                    ],
                    [
                        NodeType.SUBGRAPH,
                        { id: 34, uuid: 'uuid-34', name: 'Support', description: '', tags: [] },
                        { x: 100, y: 600 },
                    ],
                ]);
            });

            it('adds the same node data as picking the flow in the Flows tab', () => {
                setUpWithShortcuts();
                hoverCanvasAt(400, 300);
                pressAltDigit(1);
                fixture.componentInstance.onContextMenu(new MouseEvent('contextmenu', { clientX: 100, clientY: 500 }));

                fixture.componentInstance.onAddNodeFromContextMenu(subgraphNodeRequest(BILLING));

                const [fromKey, fromMenu] = addedNodes();
                expect(fromKey.data).toEqual(fromMenu.data);
            });

            it.each([
                ['a flow the user cannot see', 3],
                ['the flow being edited', 4],
            ])('adds nothing and says nothing for %s', (_case, digit) => {
                setUpWithShortcuts();
                hoverCanvasAt(400, 300);

                pressAltDigit(digit);

                expect(addedNodes()).toEqual([]);
                expect(shownToasts()).toEqual([]);
            });

            it('adds nothing and says why when the flow is read-only', () => {
                setUpWithShortcuts({ canUpdateFlows: false });
                hoverCanvasAt(400, 300);

                pressAltDigit(1);

                expect(addedNodes()).toEqual([]);
                expect(shownToasts()).toEqual(['You have read-only access to this flow.']);
            });
        });
    });

    describe('canvas panning', () => {
        let fixture: ComponentFixture<FlowGraphComponent>;
        let canvas: { transform: { position: { x: number; y: number } } };
        const attached: HTMLElement[] = [];

        function setUp(options: { isPreview?: boolean; canUpdateFlows?: boolean } = {}): void {
            fixture = mount(
                options.isPreview ?? false,
                { nodes: [createStartNode(), noteNode()], connections: [] },
                undefined,
                options.canUpdateFlows ?? true
            );
            const fake = {
                transform: { position: { x: 100, y: 100 } },
                getPosition(): { x: number; y: number } {
                    return fake.transform.position;
                },
                redraw: (): void => undefined,
                emitCanvasChangeEvent: (): void => undefined,
            };
            canvas = fake;
            fixture.componentInstance['fCanvasComponent'] = fake as unknown as FlowGraphComponent['fCanvasComponent'];
        }

        function press(init: KeyboardEventInit, target: EventTarget = document.body): KeyboardEvent {
            const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
            target.dispatchEvent(event);
            return event;
        }

        function attach<T extends HTMLElement>(element: T, parent: HTMLElement = document.body): T {
            parent.appendChild(element);
            attached.push(element);
            return element;
        }

        afterEach(() => attached.splice(0).forEach((element) => element.remove()));

        it.each([
            ['ArrowRight', {}, { x: 60, y: 100 }],
            ['ArrowLeft', {}, { x: 140, y: 100 }],
            ['ArrowDown', {}, { x: 100, y: 60 }],
            ['ArrowUp', {}, { x: 100, y: 140 }],
            ['ArrowRight', { ctrlKey: true }, { x: -100, y: 100 }],
            ['ArrowUp', { ctrlKey: true }, { x: 100, y: 300 }],
        ] as const)('moves the canvas on %s %o', (key, modifiers, expected) => {
            setUp();

            press({ code: key, key, ...modifiers });

            expect(canvas.transform.position).toEqual(expected);
        });

        it('keeps moving while the key is held', () => {
            setUp();

            press({ code: 'ArrowRight', key: 'ArrowRight' });
            press({ code: 'ArrowRight', key: 'ArrowRight', repeat: true });
            press({ code: 'ArrowRight', key: 'ArrowRight', repeat: true });

            expect(canvas.transform.position).toEqual({ x: -20, y: 100 });
        });

        it.each([
            ['the flow is read-only', { canUpdateFlows: false }],
            ['the canvas shows a version preview', { isPreview: true }],
        ])('still moves the canvas when %s', (_case, options) => {
            setUp(options);

            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(canvas.transform.position).toEqual({ x: 60, y: 100 });
        });

        it('does not move the canvas from a text field', () => {
            setUp();
            const input = document.createElement('input');
            document.body.appendChild(input);
            attached.push(input);

            press({ code: 'ArrowRight', key: 'ArrowRight' }, input);

            expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
        });

        it('moves the canvas when the key comes from inside the canvas', () => {
            setUp();
            const insideCanvas = attach(
                document.createElement('button'),
                fixture.nativeElement.querySelector('f-flow') as HTMLElement
            );

            press({ code: 'ArrowRight', key: 'ArrowRight' }, insideCanvas);

            expect(canvas.transform.position).toEqual({ x: 60, y: 100 });
        });

        it('leaves arrows on a focused element outside the canvas to that element', () => {
            setUp();
            const outside = attach(document.createElement('button'));

            const event = press({ code: 'ArrowDown', key: 'ArrowDown' }, outside);

            expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
            expect(event.defaultPrevented).toBe(false);
        });

        it('does not move the canvas while a dialog is open', () => {
            setUp();
            (TestBed.inject(Dialog).openDialogs as unknown[]).push({});

            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
        });

        it('does not move the canvas while the node menu is open', () => {
            setUp();
            fixture.componentInstance.onContextMenu(new MouseEvent('contextmenu', { clientX: 100, clientY: 500 }));

            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
        });
    });

    describe('moving the selected nodes with the arrow keys', () => {
        let fixture: ComponentFixture<FlowGraphComponent>;
        let canvas: { transform: { position: { x: number; y: number } } };

        function setUp(options: { canUpdateFlows?: boolean; canRunFlows?: boolean; withTrigger?: boolean } = {}): void {
            fixture = mount(
                false,
                {
                    nodes: [createStartNode(), noteNode(), ...(options.withTrigger ? [scheduleTriggerNode()] : [])],
                    connections: [],
                },
                undefined,
                options.canUpdateFlows ?? true,
                options.canRunFlows ?? true
            );
            const fake = {
                transform: { position: { x: 100, y: 100 }, scaledPosition: { x: 0, y: 0 }, scale: 1 },
                getPosition(): { x: number; y: number } {
                    return fake.transform.position;
                },
                redraw: (): void => undefined,
                emitCanvasChangeEvent: (): void => undefined,
            };
            canvas = fake;
            fixture.componentInstance['fCanvasComponent'] = fake as unknown as FlowGraphComponent['fCanvasComponent'];
        }

        function select(...nodeIds: string[]): void {
            fixture.componentInstance['selectionManager'].selectedNodeIds.set(nodeIds);
        }

        function press(init: KeyboardEventInit): KeyboardEvent {
            const event = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init });
            document.body.dispatchEvent(event);
            return event;
        }

        function notePosition(): { x: number; y: number } | undefined {
            return fixture.debugElement.injector
                .get(FlowService)
                .nodes()
                .find((node) => node.id === 'note-1')?.position;
        }

        it.each([
            ['ArrowRight', {}, { x: 220, y: 0 }],
            ['ArrowLeft', {}, { x: 180, y: 0 }],
            ['ArrowDown', {}, { x: 200, y: 20 }],
            ['ArrowUp', {}, { x: 200, y: -20 }],
            ['ArrowRight', { shiftKey: true }, { x: 400, y: 0 }],
            ['ArrowUp', { shiftKey: true }, { x: 200, y: -200 }],
        ] as const)('moves a selected node one dot on %s, ten with Shift %o', (key, modifiers, expected) => {
            setUp();
            select('note-1');

            const event = press({ code: key, key, ...modifiers });

            expect(notePosition()).toEqual(expected);
            expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
            expect(event.defaultPrevented).toBe(true);
        });

        it('moves every selected node together', () => {
            setUp();
            const flowService = fixture.debugElement.injector.get(FlowService);
            const startNode = () => flowService.nodes().find((node) => node.type === NodeType.START)!;
            const startBefore = startNode().position;
            select(startNode().id, 'note-1');

            press({ code: 'ArrowDown', key: 'ArrowDown' });

            expect(notePosition()).toEqual({ x: 200, y: 20 });
            expect(startNode().position.y).toBe(startBefore.y + 20);
        });

        it('makes one undo step per key press, however long the key is held', () => {
            setUp();
            select('note-1');
            const stateChanged = vi.spyOn(TestBed.inject(UndoRedoService), 'stateChanged');

            press({ code: 'ArrowRight', key: 'ArrowRight' });
            press({ code: 'ArrowRight', key: 'ArrowRight', repeat: true });
            press({ code: 'ArrowRight', key: 'ArrowRight', repeat: true });
            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(notePosition()).toEqual({ x: 280, y: 0 });
            expect(stateChanged).toHaveBeenCalledTimes(2);
        });

        it('pans the canvas as before when nothing is selected, and Shift + arrow does nothing', () => {
            setUp();

            press({ code: 'ArrowRight', key: 'ArrowRight' });
            const shifted = press({ code: 'ArrowRight', key: 'ArrowRight', shiftKey: true });

            expect(canvas.transform.position).toEqual({ x: 60, y: 100 });
            expect(notePosition()).toEqual({ x: 200, y: 0 });
            expect(shifted.defaultPrevented).toBe(false);
        });

        it('still pans fast with Ctrl + arrow while a node is selected', () => {
            setUp();
            select('note-1');

            press({ code: 'ArrowRight', key: 'ArrowRight', ctrlKey: true });

            expect(canvas.transform.position).toEqual({ x: -100, y: 100 });
            expect(notePosition()).toEqual({ x: 200, y: 0 });
        });

        it('says why and moves nothing in a read-only flow', () => {
            setUp({ canUpdateFlows: false });
            select('note-1');
            const notifyBlocked = vi
                .spyOn(fixture.debugElement.injector.get(FlowReadOnlyService), 'notifyBlocked')
                .mockImplementation(() => undefined);

            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(notePosition()).toEqual({ x: 200, y: 0 });
            expect(notifyBlocked).toHaveBeenCalled();
        });

        it('moves the nodes it can and says why the others stay, once per key press', () => {
            setUp({ canRunFlows: false, withTrigger: true });
            select('note-1', 'schedule-1');
            const flowService = fixture.debugElement.injector.get(FlowService);
            const notifyNodeTypeBlocked = vi
                .spyOn(fixture.debugElement.injector.get(FlowReadOnlyService), 'notifyNodeTypeBlocked')
                .mockImplementation(() => undefined);

            press({ code: 'ArrowRight', key: 'ArrowRight' });
            press({ code: 'ArrowRight', key: 'ArrowRight', repeat: true });

            expect(notePosition()).toEqual({ x: 240, y: 0 });
            expect(flowService.nodes().find((node) => node.id === 'schedule-1')?.position).toEqual({ x: 0, y: 400 });
            expect(notifyNodeTypeBlocked).toHaveBeenCalledOnce();
            expect(notifyNodeTypeBlocked).toHaveBeenCalledWith(NodeType.SCHEDULE_TRIGGER);
        });

        describe('when the node reaches the edge of the visible canvas', () => {
            // jsdom has no layout: give the canvas a 520 x 400 box at the window's top left.
            function layOutCanvas(): void {
                const flowHost = fixture.nativeElement.querySelector('f-flow') as HTMLElement;
                vi.spyOn(flowHost, 'getBoundingClientRect').mockReturnValue(new DOMRect(0, 0, 520, 400));
            }

            it('scrolls the canvas by as much as the node went past the edge', () => {
                setUp();
                layOutCanvas();
                select('note-1');
                canvas.transform.position = { x: -100, y: 100 };

                // The note spans 100..300 on screen; a Shift step right takes it to 300..500, 20px past the
                // limit (40px from the 520px edge), so the canvas moves 20px left.
                press({ code: 'ArrowRight', key: 'ArrowRight', shiftKey: true });

                expect(notePosition()).toEqual({ x: 400, y: 0 });
                expect(canvas.transform.position).toEqual({ x: -120, y: 100 });
            });

            it('scrolls no further than the step, so a node already off screen does not make the canvas jump', () => {
                setUp();
                layOutCanvas();
                select('note-1');
                canvas.transform.position = { x: -400, y: 100 };

                // The note spans -200..0 on screen, far past the left limit; one step left scrolls one step.
                press({ code: 'ArrowLeft', key: 'ArrowLeft' });

                expect(notePosition()).toEqual({ x: 180, y: 0 });
                expect(canvas.transform.position).toEqual({ x: -380, y: 100 });
            });

            it('treats the open side panel as the right edge', () => {
                setUp();
                layOutCanvas();
                select('note-1');
                canvas.transform.position = { x: -100, y: 100 };
                fixture.componentInstance['nodePanelShell'] = {
                    panelLeftEdge: () => 400,
                } as unknown as FlowGraphComponent['nodePanelShell'];

                // The panel starts at 400, so the limit is 360; the Shift step to 300..500 is 140px past it.
                press({ code: 'ArrowRight', key: 'ArrowRight', shiftKey: true });

                expect(canvas.transform.position).toEqual({ x: -240, y: 100 });
            });

            it('leaves the canvas still while the node stays inside', () => {
                setUp();
                layOutCanvas();
                select('note-1');

                press({ code: 'ArrowDown', key: 'ArrowDown' });

                expect(notePosition()).toEqual({ x: 200, y: 20 });
                expect(canvas.transform.position).toEqual({ x: 100, y: 100 });
            });

            it('follows a long Shift step past the top edge', () => {
                setUp();
                layOutCanvas();
                select('note-1');

                // The note's top moves from 100 to -100 on screen; the top limit is 40.
                press({ code: 'ArrowUp', key: 'ArrowUp', shiftKey: true });

                expect(notePosition()).toEqual({ x: 200, y: -200 });
                expect(canvas.transform.position).toEqual({ x: 100, y: 240 });
            });
        });

        it('moves nothing while a dialog is open', () => {
            setUp();
            select('note-1');
            (TestBed.inject(Dialog).openDialogs as unknown[]).push({});

            press({ code: 'ArrowRight', key: 'ArrowRight', shiftKey: true });
            press({ code: 'ArrowRight', key: 'ArrowRight' });

            expect(notePosition()).toEqual({ x: 200, y: 0 });
        });
    });

    describe('showing a node picked in the node search', () => {
        it.each([
            ['brings a zoomed-out canvas back to 100% around the node', 0.5, 'resetScaleAndCenterGroupOrNode'],
            ['only centres the node at 100% or closer', 1, 'centerGroupOrNode'],
        ] as const)('%s', (_case, scale, expectedCall) => {
            const fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] });
            const canvas = {
                getScale: () => scale,
                resetScaleAndCenterGroupOrNode: vi.fn(),
                centerGroupOrNode: vi.fn(),
            };
            fixture.componentInstance['fCanvasComponent'] = canvas as unknown as FlowGraphComponent['fCanvasComponent'];

            fixture.componentInstance.onZoomInNode(noteNode());

            expect(canvas[expectedCall]).toHaveBeenCalledWith('note-1', true);
            const otherCall =
                expectedCall === 'centerGroupOrNode' ? 'resetScaleAndCenterGroupOrNode' : 'centerGroupOrNode';
            expect(canvas[otherCall]).not.toHaveBeenCalled();
        });
    });

    describe('viewport', () => {
        function fakeCanvas(): {
            transform: { position: { x: number; y: number }; scaledPosition: { x: number; y: number }; scale: number };
            redraw: ReturnType<typeof vi.fn>;
            fitToScreen: ReturnType<typeof vi.fn>;
            setScale: ReturnType<typeof vi.fn>;
        } {
            return {
                transform: { position: { x: 5, y: 5 }, scaledPosition: { x: 1, y: 2 }, scale: 1 },
                redraw: vi.fn(),
                fitToScreen: vi.fn(),
                setScale: vi.fn(),
            };
        }

        afterEach(() => vi.useRealTimers());

        it('applies initialViewport instead of fitting to screen, and captures it back', () => {
            const fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] });
            const component = fixture.componentInstance;
            const canvas = fakeCanvas();
            component['fCanvasComponent'] = canvas as unknown as FlowGraphComponent['fCanvasComponent'];
            component.initialViewport = { position: { x: -120, y: 40 }, scale: 0.6 };

            vi.useFakeTimers();
            component.onInitialized();
            vi.runAllTimers();

            expect(canvas.fitToScreen).not.toHaveBeenCalled();
            expect(canvas.redraw).toHaveBeenCalled();
            expect(component.captureViewport()).toEqual({ position: { x: -120, y: 40 }, scale: 0.6 });
        });

        it('fits to screen when no initialViewport is given', () => {
            const fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] });
            const component = fixture.componentInstance;
            const canvas = fakeCanvas();
            component['fCanvasComponent'] = canvas as unknown as FlowGraphComponent['fCanvasComponent'];

            vi.useFakeTimers();
            component.onInitialized();
            vi.runAllTimers();

            expect(canvas.fitToScreen).toHaveBeenCalled();
            // position + scaledPosition, as Foblex reports it
            expect(component.captureViewport()).toEqual({ position: { x: 6, y: 7 }, scale: 1 });
        });
    });

    describe('version diff canvas', () => {
        const KEPT_NOTE = noteNode();
        const REMOVED_NOTE: GraphNoteModel = { ...noteNode(), id: 'note-removed', position: { x: 600, y: 0 } };
        const DIFF_STATE: FlowDiffCanvasState = {
            nodes: new Map([
                [KEPT_NOTE.id, { status: 'unchanged', fields: [], missingReferences: [] }],
                [REMOVED_NOTE.id, { status: 'deleted', fields: [], missingReferences: [] }],
            ]),
            connections: new Map(),
            versionOnlyPortIds: new Set(),
            currentOnlyRoutePortIds: new Set(),
            nodeIdByKey: new Map(),
        };

        function mountDiff(flowState: FlowModel, diffState: FlowDiffCanvasState | null = DIFF_STATE) {
            return mount(true, flowState, undefined, true, true, diffState);
        }

        function select(component: FlowGraphComponent, nodeIds: string[]): void {
            component['fFlowComponent'] = {
                getSelection: () => ({ fNodeIds: nodeIds, fGroupIds: [], fConnectionIds: [] }),
            } as unknown as FlowGraphComponent['fFlowComponent'];
        }

        describe('the Domain window of a Start node a restore changes', () => {
            const START = { ...createStartNode(), data: { initialState: { variables: { topic: 'b' } } } };
            const VARIABLES_CHANGE = {
                path: 'variables',
                field: 'variables',
                status: 'changed' as const,
                current: { variables: { topic: 'a' } },
                version: { variables: { topic: 'b' } },
            };
            const diffWithStart = (
                status: 'changed' | 'unchanged',
                fields = [VARIABLES_CHANGE]
            ): FlowDiffCanvasState => ({
                nodes: new Map([[START.id, { status, fields, missingReferences: [] }]]),
                connections: new Map(),
                versionOnlyPortIds: new Set(),
                currentOnlyRoutePortIds: new Set(),
                nodeIdByKey: new Map(),
            });

            /** The variables diff each opened Domain window was given (Start node, then the toolbar button). */
            function variablesDiffsShown(diffState: FlowDiffCanvasState | null): unknown[] {
                const component = mountDiff({ nodes: [START], connections: [] }, diffState).componentInstance;
                const dialogOpen = (TestBed.inject(Dialog) as unknown as { open: ReturnType<typeof vi.fn> }).open;
                dialogOpen.mockReturnValue({ closed: of(null) });

                component.onOpenNodePanel(START);
                component.onDomainClick();

                return dialogOpen.mock.calls.map(([, config]) => config.data.variablesDiff);
            }

            it('gets the variables on the canvas and in the version as JSON (Start node and toolbar)', () => {
                const expected = {
                    current: '{\n  "variables": {\n    "topic": "a"\n  }\n}',
                    version: '{\n  "variables": {\n    "topic": "b"\n  }\n}',
                };

                expect(variablesDiffsShown(diffWithStart('changed'))).toEqual([expected, expected]);
            });

            it.each([
                { case: 'the variables are unchanged', diffState: () => diffWithStart('changed', []) },
                { case: 'the Start node is unchanged', diffState: () => diffWithStart('unchanged') },
                { case: 'on the Preview tab (no diff)', diffState: () => null },
            ])('gets no diff when $case', ({ diffState }) => {
                expect(variablesDiffsShown(diffState())).toEqual([null, null]);
            });
        });

        it('copies the version nodes of a selection, never a node a restore removes, and says why', () => {
            const component = mountDiff({ nodes: [KEPT_NOTE, REMOVED_NOTE], connections: [] }).componentInstance;
            const info = vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            const copied = vi.fn();
            component.copied.subscribe(copied);
            select(component, [KEPT_NOTE.id, REMOVED_NOTE.id]);

            component.onCopy();

            expect(
                TestBed.inject(ClipboardService)
                    .getClipboardData()
                    ?.nodes.map((node) => node.id)
            ).toEqual([KEPT_NOTE.id]);
            expect(copied).toHaveBeenCalledTimes(1);
            expect(info).toHaveBeenCalledWith(
                'Nodes that a restore would remove cannot be copied',
                3000,
                'bottom-right'
            );
        });

        it('copies the version part only: no edge a restore removes, and a table at its version size', () => {
            const otherNote: GraphNoteModel = { ...noteNode(), id: 'note-2', position: { x: 0, y: 400 } };
            const keptEdge = createFlowConnection(KEPT_NOTE.id, otherNote.id, 'note-1_a', 'note-2_a');
            const removedEdge = createFlowConnection(KEPT_NOTE.id, otherNote.id, 'note-1_b', 'note-2_b');
            // One condition group: 240 high in the version; the diff canvas grew it by a removed route's row.
            const grownTable = { ...mapDecisionTableNodeToModel(liveDecisionTable), size: { width: 330, height: 300 } };
            const component = mountDiff(
                { nodes: [KEPT_NOTE, otherNote, grownTable], connections: [keptEdge, removedEdge] },
                {
                    nodes: new Map([
                        [KEPT_NOTE.id, { status: 'unchanged', fields: [], missingReferences: [] }],
                        [otherNote.id, { status: 'unchanged', fields: [], missingReferences: [] }],
                        [grownTable.id, { status: 'changed', fields: [], missingReferences: [] }],
                    ]),
                    connections: new Map([
                        [keptEdge.id, 'unchanged'],
                        [removedEdge.id, 'deleted'],
                    ]),
                    versionOnlyPortIds: new Set(),
                    currentOnlyRoutePortIds: new Set(),
                    nodeIdByKey: new Map(),
                }
            ).componentInstance;
            select(component, [KEPT_NOTE.id, otherNote.id, grownTable.id]);

            component.onCopy();

            const copied = TestBed.inject(ClipboardService).getClipboardData()!;
            expect(copied.connections.map((connection) => connection.id)).toEqual([keptEdge.id]);
            expect(copied.nodes.find((node) => node.id === grownTable.id)?.size).toEqual({ width: 330, height: 240 });
        });

        it('copies nothing when the selection holds only nodes a restore removes', () => {
            const component = mountDiff({ nodes: [KEPT_NOTE, REMOVED_NOTE], connections: [] }).componentInstance;
            vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            const copied = vi.fn();
            component.copied.subscribe(copied);
            select(component, [REMOVED_NOTE.id]);

            component.onCopy();

            expect(TestBed.inject(ClipboardService).getClipboardData()).toBeNull();
            expect(copied).not.toHaveBeenCalled();
        });

        it('draws a node a restore removes behind the others, until it is hovered', () => {
            const component = mountDiff({ nodes: [KEPT_NOTE, REMOVED_NOTE], connections: [] }).componentInstance;

            expect(component.getNodeZIndex(REMOVED_NOTE)).toBeLessThan(component.getNodeZIndex(KEPT_NOTE));
            component.hoveredNodeId.set(REMOVED_NOTE.id);
            expect(component.getNodeZIndex(REMOVED_NOTE)).toBeGreaterThan(component.getNodeZIndex(KEPT_NOTE));
        });

        // A decision table on both sides carries the route ports of both; one only the canvas has is not in its data.
        const table = mapDecisionTableNodeToModel(liveDecisionTable);
        const canvasOnlyGroup = { ...table.data.table.condition_groups[0], group_name: 'canvas only' };
        const unionTable = {
            ...table,
            ports: generatePortsForDecisionTableNode(table.id, [...table.data.table.condition_groups, canvasOnlyGroup]),
        };
        const canvasOnlyPortId = `${table.id}_decision-out-canvas-only`;
        const tablePortIds = () =>
            (
                TestBed.inject(FlowService)
                    .nodes()
                    .find((node) => node.id === table.id)?.ports ?? []
            ).map((port) => port.id);

        it('keeps the ports a diff canvas gives its nodes', () => {
            mountDiff({ nodes: [unionTable], connections: [] });

            expect(tablePortIds()).toContain(canvasOnlyPortId);
        });

        it('still fits the ports of a plain canvas to the node data', () => {
            mountDiff({ nodes: [unionTable], connections: [] }, null);

            expect(tablePortIds()).not.toContain(canvasOnlyPortId);
        });

        describe('the hover title of an edge (colour is not its only status cue)', () => {
            const otherNote: GraphNoteModel = { ...noteNode(), id: 'note-2', position: { x: 0, y: 400 } };
            const edge = createFlowConnection(KEPT_NOTE.id, otherNote.id, 'note-1_a', 'note-2_a');

            function edgeTitle(diffState: FlowDiffCanvasState | null): string | null {
                const component = mountDiff(
                    { nodes: [KEPT_NOTE, otherNote], connections: [edge] },
                    diffState
                ).componentInstance;
                return component['connectionDiffTitle'](edge.id);
            }

            const diffWithEdge = (status: EdgeDiffStatus): FlowDiffCanvasState => ({
                ...DIFF_STATE,
                connections: new Map([[edge.id, status]]),
            });

            it.each([
                { status: 'added' as const, expected: 'Restore adds this connection' },
                { status: 'deleted' as const, expected: 'Restore removes this connection' },
                { status: 'unchanged' as const, expected: null },
            ])('titles an $status edge "$expected"', ({ status, expected }) => {
                expect(edgeTitle(diffWithEdge(status))).toBe(expected);
            });

            it('is none off a diff canvas', () => {
                expect(edgeTitle(null)).toBeNull();
            });
        });
    });

    describe('Viewer (no Flows:Update) in the live editor', () => {
        it('blocks edits with the read-only-access message, shown once, and still copies', () => {
            const fixture = mount(false, { nodes: [createStartNode(), noteNode()], connections: [] }, undefined, false);
            const component = fixture.componentInstance;
            const info = vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            const copy = vi.spyOn(TestBed.inject(ClipboardService), 'copy');
            component['fFlowComponent'] = {
                getSelection: () => ({ fNodeIds: ['note-1'], fGroupIds: [], fConnectionIds: [] }),
            } as unknown as FlowGraphComponent['fFlowComponent'];

            component.onPaste();
            component.onDelete();
            component.onCopy();

            expect(component.editGestureTrigger()).toBe(false);
            expect(info).toHaveBeenCalledTimes(1);
            expect(info).toHaveBeenCalledWith('You have read-only access to this flow.');
            expect(copy).toHaveBeenCalled();
        });
    });

    describe('trigger nodes and the Use permission on flows', () => {
        /** Stands in for the node body, which is not under test; Foblex's fNode sits on the same element. */
        @Component({ selector: 'app-flow-base-node', template: '' })
        class FlowBaseNodeStubComponent {
            readonly node = input<NodeModel>();
            readonly multiSelectActive = input<boolean>(false);
            readonly portMouseenter = output<void>();
            readonly editClicked = output<NodeModel>();
            readonly deleteClicked = output<NodeModel>();
            readonly unpackClicked = output<void>();
        }

        const WITH_USE = { user: 'may update and run flows', flowActions: FLOW_ACTIONS_WITH_USE, blocked: false };
        const WITHOUT_USE = {
            user: 'may update but not run flows',
            flowActions: FLOW_ACTIONS_WITHOUT_USE,
            blocked: true,
        };

        let fixture: ComponentFixture<FlowGraphComponent>;
        let flowService: FlowService;
        let info: ReturnType<typeof vi.spyOn>;
        let warning: ReturnType<typeof vi.spyOn>;

        afterEach(() => {
            fixture?.destroy();
            vi.useRealTimers();
            vi.unstubAllGlobals();
        });

        /**
         * The real canvas template with the real Foblex canvas and the real panel shell; the user's gestures
         * arrive as the events Foblex and the child components emit into the template's bindings.
         */
        function mountCanvas(
            flowActions: ActionCode[],
            nodes: NodeModel[] = [noteNode(), scheduleTriggerNode()]
        ): FlowGraphComponent {
            // jsdom has neither layout nor ResizeObserver; Foblex only needs the observer to exist.
            vi.stubGlobal(
                'ResizeObserver',
                class {
                    observe(): void {}
                    unobserve(): void {}
                    disconnect(): void {}
                }
            );
            // Foblex warns that a canvas jsdom cannot lay out has zero height.
            vi.spyOn(console, 'warn').mockImplementation(() => undefined);
            vi.spyOn(console, 'error').mockImplementation(() => undefined);
            TestBed.configureTestingModule({
                providers: [
                    provideHttpClient(),
                    provideHttpClientTesting(),
                    { provide: Dialog, useValue: { open: vi.fn(), openDialogs: [] } },
                    usableSecretsProvider,
                    NodeAuthorshipStore,
                ],
            });
            // The editor's other children render as unknown elements.
            TestBed.overrideComponent(FlowGraphComponent, {
                set: {
                    imports: [
                        FFlowModule,
                        FZoomDirective,
                        MatTooltipModule,
                        HasPermissionDirective,
                        MouseTrackerDirective,
                        WaypointTooltipDirective,
                        FlowBaseNodeStubComponent,
                        NodePanelShellComponent,
                    ],
                    schemas: [NO_ERRORS_SCHEMA],
                },
            });
            // The schedule panel's own form is its spec's subject; here only the shell's part matters.
            TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
            grantPermissions({ [ResourceCode.Flows]: flowActions });
            const toast = TestBed.inject(ToastService);
            info = vi.spyOn(toast, 'info').mockImplementation(() => undefined);
            warning = vi.spyOn(toast, 'warning').mockImplementation(() => undefined);
            flowService = TestBed.inject(FlowService);
            fixture = TestBed.createComponent(FlowGraphComponent);
            fixture.componentRef.setInput('flowState', { nodes, connections: [] });
            fixture.componentRef.setInput('currentFlowId', 3);
            fixture.detectChanges();
            return fixture.componentInstance;
        }

        function flowNode(id: string): NodeModel | undefined {
            return flowService.nodes().find((node) => node.id === id);
        }

        function canvasNode(id: string): DebugElement {
            return fixture.debugElement
                .queryAll(By.directive(FNodeDirective))
                .find((element) => element.injector.get(FNodeDirective).fId() === id)!;
        }

        function flowElement(): DebugElement {
            return fixture.debugElement.query(By.css('f-flow'));
        }

        function child(selector: string): DebugElement {
            return fixture.debugElement.query(By.css(selector));
        }

        function pressShortcut(key: string): void {
            document.body.dispatchEvent(
                new KeyboardEvent('keydown', { key, code: `Key${key.toUpperCase()}`, ctrlKey: true, bubbles: true })
            );
            fixture.detectChanges();
        }

        function expectRunMessage(blocked: boolean): void {
            if (blocked) {
                expect(info).toHaveBeenCalledWith(TRIGGER_NODES_NEED_USE_MESSAGE);
            } else {
                expect(info).not.toHaveBeenCalledWith(TRIGGER_NODES_NEED_USE_MESSAGE);
            }
        }

        function pythonNode(id: string, position: { x: number; y: number }): NodeModel {
            return {
                id,
                backendId: null,
                type: NodeType.PYTHON,
                node_name: id,
                data: {},
                position,
                ports: generatePortsForNode(id, NodeType.PYTHON),
                size: { width: 200, height: 100 },
                input_map: {},
                output_variable_path: null,
            } as unknown as NodeModel;
        }

        function autoArrangeButton(): HTMLButtonElement {
            return (fixture.nativeElement as HTMLElement)
                .querySelector('app-svg-icon[icon="auto-arrange"]')!
                .closest('button')!;
        }

        /** Clicks Auto arrange and lets its animation and the rerouting after it run to the end. */
        function autoArrange(): void {
            vi.useFakeTimers();
            autoArrangeButton().click();
            vi.advanceTimersByTime(1000);
            fixture.detectChanges();
        }

        function boxesOverlap(first: NodeModel, second: NodeModel): boolean {
            return (
                first.position.x < second.position.x + second.size.width &&
                second.position.x < first.position.x + first.size.width &&
                first.position.y < second.position.y + second.size.height &&
                second.position.y < first.position.y + first.size.height
            );
        }

        describe.each([WITH_USE, WITHOUT_USE])('for a user who $user', ({ flowActions, blocked }) => {
            it(`disables dragging on the trigger node only: ${blocked}`, () => {
                mountCanvas(flowActions);

                expect(canvasNode('note-1').injector.get(FNodeDirective).fDraggingDisabled()).toBe(false);
                expect(canvasNode('schedule-1').injector.get(FNodeDirective).fDraggingDisabled()).toBe(blocked);
            });

            it(`keeps a trigger node in place when a selection drag carries it along: ${blocked}`, () => {
                mountCanvas(flowActions);

                canvasNode('schedule-1').triggerEventHandler('fNodePositionChange', { x: 600, y: 600 });
                canvasNode('note-1').triggerEventHandler('fNodePositionChange', { x: 600, y: 0 });

                expect(flowNode('schedule-1')!.position).toEqual(blocked ? { x: 0, y: 400 } : { x: 600, y: 600 });
                expect(flowNode('note-1')!.position).toEqual({ x: 600, y: 0 });
                expectRunMessage(blocked);
            });

            it(`keeps a trigger node's size when it is resized: ${blocked}`, () => {
                mountCanvas(flowActions);

                canvasNode('schedule-1').triggerEventHandler('fNodeSizeChange', { width: 420, height: 260 });

                expect(flowNode('schedule-1')!.size).toEqual(
                    blocked ? { width: 200, height: 100 } : { width: 420, height: 260 }
                );
            });

            it(`does not add a trigger node from the context menu: ${blocked}`, () => {
                mountCanvas(flowActions);

                flowElement().triggerEventHandler(
                    'contextmenu',
                    new MouseEvent('contextmenu', { clientX: 40, clientY: 40 })
                );
                fixture.detectChanges();
                child('app-flow-graph-context-menu').triggerEventHandler('nodeSelected', {
                    type: NodeType.WEBHOOK_TRIGGER,
                });

                const webhookNodes = flowService.nodes().filter((node) => node.type === NodeType.WEBHOOK_TRIGGER);
                expect(webhookNodes.length).toBe(blocked ? 0 : 1);
                expectRunMessage(blocked);
            });

            // Nothing in the app is a Foblex external item today, so a drop can only be refused, never add a node.
            it(`refuses a trigger node dropped on the canvas, saying why: ${blocked}`, () => {
                mountCanvas(flowActions);

                flowElement().triggerEventHandler('fCreateNode', {
                    data: { ...scheduleTriggerNode(), id: 'dropped-schedule' },
                    rect: { x: 800, y: 800 },
                });

                expect(flowNode('dropped-schedule')).toBeUndefined();
                expectRunMessage(blocked);
            });

            it(`pastes the copied nodes without the trigger nodes: ${blocked}`, async () => {
                mountCanvas(flowActions);
                // A rubber-band selection needs layout, which jsdom lacks: Foblex reports it as the user made it.
                vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                    fNodeIds: ['note-1', 'schedule-1'],
                    fGroupIds: [],
                    fConnectionIds: [],
                });

                pressShortcut('c');
                pressShortcut('v');
                // The paste selects the new nodes once they are on the canvas.
                await new Promise((resolve) => setTimeout(resolve, 0));

                const pastedTypes = flowService
                    .nodes()
                    .filter((node) => !['note-1', 'schedule-1'].includes(node.id))
                    .map((node) => node.type)
                    .sort();
                expect(pastedTypes).toEqual(
                    blocked ? [NodeType.NOTE] : [NodeType.NOTE, NodeType.SCHEDULE_TRIGGER].sort()
                );
                if (blocked) {
                    expect(warning).toHaveBeenCalledWith(
                        `1 trigger node was not pasted. ${TRIGGER_NODES_NEED_USE_MESSAGE}`,
                        6000,
                        'bottom-right'
                    );
                } else {
                    expect(warning).not.toHaveBeenCalled();
                }
            });

            it(`auto arranges the flow, leaving the trigger node where it is only without Use: ${blocked}`, () => {
                // The trigger node sits where auto arrange starts laying nodes out.
                const trigger = { ...scheduleTriggerNode(), position: { x: 100, y: 100 } };
                mountCanvas(flowActions, [
                    pythonNode('python-1', { x: 600, y: 0 }),
                    pythonNode('python-2', { x: 600, y: 300 }),
                    trigger,
                ]);
                const before = cloneFlowState(flowService.getFlowState());
                expect(autoArrangeButton().getAttribute('aria-disabled')).toBeNull();
                expect(autoArrangeButton().getAttribute('aria-label')).toBe('Auto arrange');

                autoArrange();

                const stayedPut = (id: string): boolean => {
                    const { x, y } = before.nodes.find((node) => node.id === id)!.position;
                    return flowNode(id)!.position.x === x && flowNode(id)!.position.y === y;
                };
                expect(stayedPut('schedule-1')).toBe(blocked);
                for (const id of ['python-1', 'python-2']) {
                    expect(stayedPut(id)).toBe(false);
                    expect(boxesOverlap(flowNode(id)!, flowNode('schedule-1')!)).toBe(false);
                }
                // What the flows page checks before saving: moving a trigger node needs Use.
                expect(hasTriggerNodeWrites(getNodeDiff(before, flowService.getFlowState()))).toBe(!blocked);
            });

            it(`does not extract a selection with a trigger node into a subflow: ${blocked}`, () => {
                const component = mountCanvas(flowActions);
                const extracted: Set<string>[] = [];
                component.extractToSubflow.subscribe((ids) => extracted.push(ids));

                flowElement().triggerEventHandler('fSelectionChange', { nodeIds: ['note-1', 'schedule-1'] });
                fixture.detectChanges();
                (fixture.nativeElement.querySelector('.extract-subflow-btn') as HTMLButtonElement).click();

                expect(extracted).toEqual(blocked ? [] : [new Set(['note-1', 'schedule-1'])]);
                expectRunMessage(blocked);
            });

            it(`ignores a changed trigger node coming from its panel (save and autosave): ${blocked}`, () => {
                mountCanvas(flowActions);
                const shell = child('app-node-panel-shell');

                shell.triggerEventHandler('save', { ...scheduleTriggerNode(), node_name: 'Saved name' });
                const afterSave = flowNode('schedule-1')!.node_name;
                shell.triggerEventHandler('autosave', { ...scheduleTriggerNode(), node_name: 'Autosaved name' });

                expect(afterSave).toBe(blocked ? 'Schedule #1' : 'Saved name');
                expect(flowNode('schedule-1')!.node_name).toBe(blocked ? 'Schedule #1' : 'Autosaved name');
            });

            it('still deletes a trigger node', () => {
                mountCanvas(flowActions);

                canvasNode('schedule-1').triggerEventHandler('deleteClicked', flowNode('schedule-1'));

                expect(flowNode('schedule-1')).toBeUndefined();
            });
        });

        it.each([
            { canUseSecrets: true, pasted: ['python-plain', 'python-secret'] },
            { canUseSecrets: false, pasted: ['python-plain'] },
        ])(
            'pastes a node whose code reads secrets only with Secrets:Use ($canUseSecrets)',
            async ({ canUseSecrets, pasted }) => {
                usableSecretIds = canUseSecrets ? new Set([7]) : new Set<number>();
                const secretNode = {
                    ...pythonNode('python-secret', { x: 0, y: 0 }),
                    data: { secret_ids: [7] },
                } as unknown as NodeModel;
                mountCanvas(FLOW_ACTIONS_WITH_USE, [pythonNode('python-plain', { x: 400, y: 0 }), secretNode]);
                grantPermissions({
                    [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE,
                    [ResourceCode.Secrets]: canUseSecrets ? [ActionCode.Use] : [ActionCode.Read],
                });
                vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                    fNodeIds: ['python-plain', 'python-secret'],
                    fGroupIds: [],
                    fConnectionIds: [],
                });

                pressShortcut('c');
                pressShortcut('v');
                await new Promise((resolve) => setTimeout(resolve, 0));

                const pastedNames = flowService
                    .nodes()
                    .filter((node) => !['python-plain', 'python-secret'].includes(node.id))
                    .map((node) => node.node_name)
                    .sort();
                expect(pastedNames).toEqual(pasted);
                if (canUseSecrets) {
                    expect(warning).not.toHaveBeenCalled();
                } else {
                    expect(warning).toHaveBeenCalledWith(
                        `1 node was not pasted. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`,
                        6000,
                        'bottom-right'
                    );
                }
            }
        );

        it('does not paste a node whose code also reads a secret the user cannot see', async () => {
            usableSecretIds = new Set([7]);
            const loaded = mapPythonNodeToModel({
                id: 1,
                node_name: 'python-hidden',
                python_code: {
                    code: 'def main(): pass',
                    entrypoint: 'main',
                    secrets: [
                        { id: 7, name: 'VISIBLE_KEY' },
                        { id: null, name: 'HIDDEN_KEY' },
                    ],
                },
                metadata: {},
            } as unknown as PythonNode);
            const hiddenSecretNode = { ...pythonNode('python-hidden', { x: 0, y: 0 }), data: loaded.data } as NodeModel;
            mountCanvas(FLOW_ACTIONS_WITH_USE, [hiddenSecretNode]);
            grantPermissions({
                [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE,
                [ResourceCode.Secrets]: [ActionCode.Use],
            });
            vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                fNodeIds: ['python-hidden'],
                fGroupIds: [],
                fConnectionIds: [],
            });

            pressShortcut('c');
            pressShortcut('v');
            await new Promise((resolve) => setTimeout(resolve, 0));

            const pythonNodeIds = flowService
                .nodes()
                .filter((node) => node.type === NodeType.PYTHON)
                .map((node) => node.id);
            expect(pythonNodeIds).toEqual(['python-hidden']);
            expect(warning).toHaveBeenCalledWith(
                `1 node was not pasted. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`,
                6000,
                'bottom-right'
            );
        });

        describe('pasting nodes that reference items the user cannot see', () => {
            const HIDDEN_FILE_ROW = {
                storage_file: null,
                can_list: 'unset',
                can_view: 'allow',
                can_edit: 'unset',
                can_delete: 'unset',
                reference_names: { storage_file: 'payroll.xlsx' },
            } as const;

            function agentNode(
                id: string,
                agentId: number,
                position: { x: number; y: number },
                storageItems: (typeof HIDDEN_FILE_ROW)[] = []
            ): NodeModel {
                return {
                    ...pythonNode(id, position),
                    type: NodeType.AGENT,
                    node_name: id,
                    data: {
                        name: id,
                        agent_definition: agentId,
                        surface_list: [],
                        inline_surface: {
                            instructions: '',
                            python_tools: [],
                            mcp_tools: [],
                            storage_items: storageItems,
                            knowledge: [],
                        },
                        tasks: [],
                    },
                } as unknown as NodeModel;
            }

            async function copyAndPaste(nodeIds: string[]): Promise<NodeModel[]> {
                vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                    fNodeIds: nodeIds,
                    fGroupIds: [],
                    fConnectionIds: [],
                });
                pressShortcut('c');
                pressShortcut('v');
                await new Promise((resolve) => setTimeout(resolve, 0));
                return flowService.nodes().filter((node) => !nodeIds.includes(node.id));
            }

            it('pastes an agent node without the inline surface rows of files the user cannot see, saying so', async () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [agentNode('agent-visible', 2, { x: 0, y: 0 }, [HIDDEN_FILE_ROW])]);

                const pasted = await copyAndPaste(['agent-visible']);

                expect(pasted.map((node) => (node as AgentNodeModel).data.inline_surface?.storage_items)).toEqual([[]]);
                expect(warning).toHaveBeenCalledWith(
                    "1 file access row of files you can't see was not pasted.",
                    6000,
                    'bottom-right'
                );
            });

            it('leaves out a node whose agent the user cannot see, saying so', async () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [
                    agentNode('agent-visible', 2, { x: 0, y: 0 }),
                    // Loaded from the flow: the backend names the agent it holds.
                    {
                        ...agentNode('agent-hidden', 9, { x: 400, y: 0 }),
                        referenceNames: { agent_definition: 'Payroll' },
                    },
                    // Made in this session (an agent created after the canvas opened): no name, never hidden.
                    agentNode('agent-new', 10, { x: 800, y: 0 }),
                ]);
                // The agents the canvas loaded: agents 9 and 10 are not among them.
                vi.spyOn(TestBed.inject(VisibleReferencesStore), 'isHidden').mockImplementation(
                    (kind, id) => kind === 'agent' && (id === 9 || id === 10)
                );

                const pasted = await copyAndPaste(['agent-visible', 'agent-hidden', 'agent-new']);

                expect(pasted.map((node) => node.node_name)).toEqual(['agent-visible', 'agent-new']);
                expect(warning).toHaveBeenCalledWith(
                    `1 node was not pasted. ${HIDDEN_REFERENCES_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
            });
        });

        describe('extracting a selection into a subflow, where secret code is copied like a paste', () => {
            /** A python node reading the secret 7, which the user may use, and one they can't see. */
            function hiddenSecretNode(id: string): NodeModel {
                const loaded = mapPythonNodeToModel({
                    id: 1,
                    node_name: id,
                    python_code: {
                        code: 'def main(): pass',
                        entrypoint: 'main',
                        secrets: [
                            { id: 7, name: 'VISIBLE_KEY' },
                            { id: null, name: 'HIDDEN_KEY' },
                        ],
                    },
                    metadata: {},
                } as unknown as PythonNode);
                return { ...pythonNode(id, { x: 0, y: 0 }), data: loaded.data } as NodeModel;
            }

            function extractSelection(nodeIds: string[]): Set<string>[] {
                const extracted: Set<string>[] = [];
                fixture.componentInstance.extractToSubflow.subscribe((ids) => extracted.push(ids));
                flowElement().triggerEventHandler('fSelectionChange', { nodeIds });
                fixture.detectChanges();
                (fixture.nativeElement.querySelector('.extract-subflow-btn') as HTMLButtonElement).click();
                return extracted;
            }

            beforeEach(() => (usableSecretIds = new Set([7])));

            it('leaves a node whose code reads a secret the user cannot see in the flow, and says so', () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [
                    pythonNode('python-plain', { x: 400, y: 0 }),
                    hiddenSecretNode('python-hidden'),
                ]);

                const extracted = extractSelection(['python-plain', 'python-hidden']);

                expect(extracted).toEqual([new Set(['python-plain'])]);
                expect(warning).toHaveBeenCalledWith(
                    `1 node was not moved to the subflow. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
            });

            it('leaves a node holding a row of a file the user cannot see in the flow: a move would cut it', () => {
                const hiddenRow = {
                    storage_file: null,
                    can_list: 'unset',
                    can_view: 'allow',
                    can_edit: 'unset',
                    can_delete: 'unset',
                    reference_names: { storage_file: 'payroll.xlsx' },
                } as const;
                mountCanvas(FLOW_ACTIONS_WITH_USE, [
                    pythonNode('python-plain', { x: 400, y: 0 }),
                    { ...pythonNode('python-files', { x: 0, y: 0 }), storageAccessList: [hiddenRow] } as NodeModel,
                ]);

                const extracted = extractSelection(['python-plain', 'python-files']);

                expect(extracted).toEqual([new Set(['python-plain'])]);
                expect(warning).toHaveBeenCalledWith(
                    `1 node was not moved to the subflow. ${HIDDEN_FILE_ROWS_MOVE_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
            });

            it('extracts nothing when every selected node is locked, and only says so', () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [
                    hiddenSecretNode('python-hidden-1'),
                    { ...hiddenSecretNode('python-hidden-2'), position: { x: 400, y: 0 } },
                ]);

                const extracted = extractSelection(['python-hidden-1', 'python-hidden-2']);

                expect(extracted).toEqual([]);
                expect(warning).toHaveBeenCalledWith(
                    `2 nodes were not moved to the subflow. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
            });
        });

        describe('file nodes, for a user without any Files permission', () => {
            function fileExtractorNode(storageAccessList: NodeModel['storageAccessList'] = []): NodeModel {
                return {
                    ...pythonNode('file-extractor-1', { x: 0, y: 0 }),
                    type: NodeType.FILE_EXTRACTOR,
                    node_name: 'File Extractor #1',
                    storageAccessList,
                } as unknown as NodeModel;
            }

            it.each([NodeType.FILE_EXTRACTOR, NodeType.AUDIO_TO_TEXT])(
                'adds a %s node from the context menu',
                (type) => {
                    mountCanvas(FLOW_ACTIONS_WITH_USE);
                    grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });

                    flowElement().triggerEventHandler(
                        'contextmenu',
                        new MouseEvent('contextmenu', { clientX: 40, clientY: 40 })
                    );
                    fixture.detectChanges();
                    child('app-flow-graph-context-menu').triggerEventHandler('nodeSelected', { type });

                    expect(flowService.nodes().filter((node) => node.type === type).length).toBe(1);
                }
            );

            it('pastes a file node without the rows of files the user cannot see, saying so', async () => {
                const hiddenRow = {
                    storage_file: null,
                    can_list: 'unset',
                    can_view: 'allow',
                    can_edit: 'unset',
                    can_delete: 'unset',
                    reference_names: { storage_file: 'payroll.xlsx' },
                } as const;
                mountCanvas(FLOW_ACTIONS_WITH_USE, [fileExtractorNode([hiddenRow])]);
                grantPermissions({ [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE });
                vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                    fNodeIds: ['file-extractor-1'],
                    fGroupIds: [],
                    fConnectionIds: [],
                });

                pressShortcut('c');
                pressShortcut('v');
                await new Promise((resolve) => setTimeout(resolve, 0));

                const pasted = flowService.nodes().filter((node) => node.id !== 'file-extractor-1');
                expect(pasted.map((node) => [node.type, node.storageAccessList])).toEqual([
                    [NodeType.FILE_EXTRACTOR, []],
                ]);
                expect(warning).toHaveBeenCalledWith(
                    "1 file access row of files you can't see was not pasted.",
                    6000,
                    'bottom-right'
                );
            });
        });

        // Auto arrange needs two nodes it may move; a trigger node counts only for a user with Use.
        it.each([
            { flow: 'one other node and a trigger node', use: false, otherNodes: 1, disabled: true },
            { flow: 'one other node and a trigger node', use: true, otherNodes: 1, disabled: false },
            { flow: 'two other nodes and a trigger node', use: false, otherNodes: 2, disabled: false },
            { flow: 'only a trigger node', use: false, otherNodes: 0, disabled: true },
        ])(
            'Auto arrange on $flow, for a user with Use: $use, is disabled: $disabled',
            ({ use, otherNodes, disabled }) => {
                const others = Array.from({ length: otherNodes }, (_, index) =>
                    pythonNode(`python-${index}`, { x: 400 * index, y: 0 })
                );
                mountCanvas(use ? FLOW_ACTIONS_WITH_USE : FLOW_ACTIONS_WITHOUT_USE, [...others, scheduleTriggerNode()]);

                expect(autoArrangeButton().getAttribute('aria-disabled') === 'true').toBe(disabled);
            }
        );

        it('leaves a trigger node in place when a saved decision table grows over it, but moves the others', () => {
            const table = mapGraphDtoToFlowModel(liveGraph).nodes.find((node) => node.type === NodeType.TABLE)!;
            const tableAtOrigin = { ...table, position: { x: 0, y: 0 } };
            const triggerUnderTable = { ...scheduleTriggerNode(), position: { x: 40, y: 40 } };
            const noteUnderTable = { ...noteNode(), position: { x: 60, y: 60 } };
            mountCanvas(FLOW_ACTIONS_WITHOUT_USE, [tableAtOrigin, triggerUnderTable, noteUnderTable]);

            child('app-node-panel-shell').triggerEventHandler('save', tableAtOrigin);

            expect(flowNode('schedule-1')!.position).toEqual({ x: 40, y: 40 });
            expect(flowNode('note-1')!.position).not.toEqual({ x: 60, y: 60 });
        });

        it('saves the flow while a trigger node panel is open, as the read-only panel has nothing to commit', async () => {
            const component = mountCanvas(FLOW_ACTIONS_WITHOUT_USE);
            TestBed.inject(SidePanelService).setSelectedNodeId('schedule-1');
            fixture.detectChanges();
            // The shell picks up the panel instance in a setTimeout(0) after the outlet renders.
            await new Promise((resolve) => setTimeout(resolve, 0));
            fixture.detectChanges();
            const saved: FlowModel[] = [];
            component.save.subscribe((flow) => saved.push(flow));

            // What the flow page calls on its Save button and Ctrl+S.
            component.emitSave();

            expect(saved).toEqual([flowService.getFlowState()]);
        });

        describe('partial import', () => {
            function importFile(): HttpTestingController {
                const file = new File(['{}'], 'nodes.json');
                vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(function (this: HTMLInputElement) {
                    Object.defineProperty(this, 'files', { value: [file] });
                    this.dispatchEvent(new Event('change'));
                });
                child('app-flow-export-import-button').triggerEventHandler('import');
                return TestBed.inject(HttpTestingController);
            }

            let success: ReturnType<typeof vi.spyOn>;
            const agentTask = { instructions: '', output_schema: {} };

            // What the backend returns: rows it rolled back, so every id below is new to the flow.
            const importedContent = {
                python_node_list: [
                    { ...livePython, id: 1982, node_number: 1, node_name: 'A', metadata: { position: { x: 0, y: 0 } } },
                    {
                        ...livePython,
                        id: 1983,
                        node_number: 2,
                        node_name: 'B',
                        metadata: { position: { x: 300, y: 50 } },
                    },
                ],
                agent_node_list: [
                    {
                        ...liveAgent,
                        id: 1984,
                        node_number: 3,
                        metadata: { position: { x: 600, y: 0 } },
                        tasks: [
                            { ...agentTask, id: 900, name: 'Draft', order: 0, context_tasks: [] },
                            { ...agentTask, id: 901, name: 'Review', order: 1, context_tasks: [900] },
                        ],
                    },
                ],
                edge_list: [{ id: 2, graph: 3, start_node_id: 1982, end_node_id: 1983, metadata: {} }],
            };

            /**
             * Imports `importedContent` into a flow whose note is unsaved; returns the flow from before.
             * `beforeResponse` runs while the request is in flight.
             */
            async function importNodes(beforeResponse: () => void = () => undefined): Promise<FlowModel> {
                mountCanvas(FLOW_ACTIONS_WITH_USE);
                success = vi.spyOn(TestBed.inject(ToastService), 'success').mockImplementation(() => undefined);
                flowService.setNodeNumberFloor(20);
                const before = flowService.getFlowState();

                const http = importFile();
                beforeResponse();
                http.expectOne((request) => request.url.endsWith('graphs/3/partial-import/')).flush({
                    content: importedContent,
                    summary: {},
                });
                // The import selects the new nodes and fits the canvas once they are on it.
                await new Promise((resolve) => setTimeout(resolve, 0));
                // The lists of referenceable items the canvas loads on open are not under test here.
                http.match((request) =>
                    ['/agent-definitions/', '/graph-light/', '/source-collections/'].some((path) =>
                        request.url.includes(path)
                    )
                );
                http.verify();
                return before;
            }

            it('explains the refusal of a file with trigger nodes to a user without Flows:Use, importing nothing', () => {
                mountCanvas(FLOW_ACTIONS_WITHOUT_USE);
                const nodesBefore = flowService.nodes();
                const confirm = vi
                    .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
                    .mockReturnValue(of('close'));
                const error = vi.spyOn(TestBed.inject(ToastService), 'error').mockImplementation(() => undefined);

                importFile()
                    .expectOne(
                        (request) => request.method === 'POST' && request.url.endsWith('graphs/3/partial-import/')
                    )
                    .flush(
                        {
                            code: 'flow_with_trigger_nodes_requires_use_permission',
                            message: 'This file contains trigger nodes.',
                        },
                        { status: 403, statusText: 'Forbidden' }
                    );

                expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ title: USE_PERMISSION_REQUIRED_TITLE }));
                expect(error).not.toHaveBeenCalled();
                expect(flowService.nodes()).toBe(nodesBefore);
            });

            it('adds the nodes unsaved, like a paste, right of the flow, without reloading it or needing it saved', async () => {
                const before = await importNodes();

                const existingIds = new Set(before.nodes.map((node) => node.id));
                const imported = flowService.nodes().filter((node) => !existingIds.has(node.id));
                const maxRightEdge = Math.max(...before.nodes.map((node) => node.position.x + node.size.width));
                expect(imported.map((node) => [node.node_name, node.backendId, node.nodeNumber])).toEqual([
                    ['A', null, 21],
                    ['B', null, 22],
                    [liveAgent.node_name, null, 23],
                ]);
                for (const node of imported) {
                    expect(node.position.x).toBeGreaterThan(maxRightEdge);
                }
                const [nodeA, nodeB] = imported;
                expect(flowService.connections()).toEqual([
                    expect.objectContaining({ sourceNodeId: nodeA.id, targetNodeId: nodeB.id }),
                ]);
                expect(success).toHaveBeenCalledWith('Import successful', 3000, 'bottom-right');
            });

            it('discards a response that arrives once the editor is locked, saying so', async () => {
                const before = await importNodes(() => fixture.componentRef.setInput('isSaving', true));

                expect(flowService.nodes()).toEqual(before.nodes);
                expect(warning).toHaveBeenCalledWith(
                    'Import discarded: the editor was busy. Try again.',
                    4000,
                    'bottom-right'
                );
                expect(success).not.toHaveBeenCalled();
            });

            it('sends the imported nodes, their edge and agent tasks as new rows on the next flow save', async () => {
                const before = await importNodes();

                const current = flowService.getFlowState();
                const idMap = buildUuidToBackendIdMap(current.nodes);
                const payload = buildBulkSavePayload(
                    3,
                    getNodeDiff(before, current),
                    getConnectionDiff(before, current, idMap),
                    current,
                    idMap,
                    1
                );

                const [nodeA, nodeB] = flowService.nodes().filter((node) => node.type === NodeType.PYTHON);
                expect(payload['python_node_list']).toEqual([
                    expect.objectContaining({ id: null, temp_id: nodeA.id }),
                    expect.objectContaining({ id: null, temp_id: nodeB.id }),
                ]);
                expect(payload['edge_list']).toEqual([{ graph: 3, start_temp_id: nodeA.id, end_temp_id: nodeB.id }]);
                // The task ids were rows the backend rolled back: the context goes by temp id instead.
                const [agent] = payload['agent_node_list'] as { tasks: AgentNodeTaskWrite[] }[];
                const [draft, review] = agent.tasks;
                expect(agent.tasks.map((task) => task.id)).toEqual([undefined, undefined]);
                expect(review).toEqual(
                    expect.objectContaining({ context_task_ids: [], context_task_temp_ids: [draft.temp_id] })
                );
            });
        });
    });

    // The Continue rule's canvas half: a route-code output whose row has Continue on
    // cannot be wired, by drawing a connection or by dragging an existing one onto it.
    describe('Classification Decision Table route ports with Continue on', () => {
        const BLOCKED_PORT = 'table1_decision-route-approve';
        const OPEN_PORT = 'table1_decision-route-reject';

        function rule(routeCode: string, continueFlag: boolean, order: number): ConditionGroup {
            return {
                group_name: routeCode,
                group_type: 'simple',
                expression: null,
                conditions: [],
                manipulation: null,
                next_node: null,
                order,
                route_code: routeCode,
                continue_flag: continueFlag,
                dock_visible: true,
            };
        }

        function tableNode(): ClassificationDecisionTableNodeModel {
            const rows = [rule('approve', true, 1), rule('reject', false, 2)];
            return {
                id: 'table1',
                backendId: null,
                type: NodeType.CLASSIFICATION_TABLE,
                node_name: 'Triage',
                data: { name: 'Triage', table: { condition_groups: rows } },
                position: { x: 0, y: 0 },
                ports: generatePortsForClassificationDecisionTableNode('table1', rows),
                size: { width: 300, height: 200 },
                input_map: {},
                output_variable_path: null,
            } as unknown as ClassificationDecisionTableNodeModel;
        }

        function pythonNode(id: string): NodeModel {
            return {
                id,
                backendId: null,
                type: NodeType.PYTHON,
                node_name: id,
                data: {},
                position: { x: 400, y: 0 },
                ports: generatePortsForNode(id, NodeType.PYTHON),
                size: { width: 200, height: 100 },
                input_map: {},
                output_variable_path: null,
            } as unknown as NodeModel;
        }

        let component: FlowGraphComponent;
        let flowService: FlowService;
        let warning: ReturnType<typeof vi.spyOn>;

        function setUp(connections: FlowModel['connections'] = []): void {
            const fixture = mount(false, {
                nodes: [tableNode(), pythonNode('py1'), pythonNode('py2')],
                connections,
            });
            component = fixture.componentInstance;
            flowService = TestBed.inject(FlowService);
            warning = vi.spyOn(TestBed.inject(ToastService), 'warning').mockImplementation(() => undefined);
        }

        function connect(fOutputId: string, fInputId: string): void {
            component.onConnectionAdded({ fOutputId, fInputId } as unknown as FCreateConnectionEvent);
        }

        it('refuses to wire a route code whose row has Continue on, and says why', () => {
            setUp();

            connect(BLOCKED_PORT, 'py1_python-in');

            expect(flowService.connections()).toEqual([]);
            expect(warning).toHaveBeenCalledExactlyOnceWith(
                CDT_ROUTE_CONTINUE_COPY.routePortBlockedByContinue,
                5000,
                'bottom-right'
            );
        });

        it('wires a route code whose row has Continue off', () => {
            setUp();

            connect(OPEN_PORT, 'py1_python-in');

            expect(flowService.connections().map((connection) => connection.sourcePortId)).toEqual([OPEN_PORT]);
            expect(warning).not.toHaveBeenCalled();
        });

        it('leaves connections from other node types alone', () => {
            setUp();

            connect('py1_python-out', 'py2_python-in');

            expect(flowService.connections().map((connection) => connection.sourcePortId)).toEqual(['py1_python-out']);
            expect(warning).not.toHaveBeenCalled();
        });

        it('refuses to move an existing connection onto a blocked route port', () => {
            const existing = createFlowConnection('table1', 'py1', OPEN_PORT, 'py1_python-in');
            setUp([existing]);

            component.onReassignConnection({
                connectionId: existing.id,
                endpoint: 'source',
                nextSourceId: BLOCKED_PORT,
            } as unknown as FReassignConnectionEvent);

            expect(flowService.connections().map((connection) => connection.sourcePortId)).toEqual([OPEN_PORT]);
            expect(warning).toHaveBeenCalledExactlyOnceWith(
                CDT_ROUTE_CONTINUE_COPY.routePortBlockedByContinue,
                5000,
                'bottom-right'
            );
        });

        it('still moves a connection to a new target from an open route port', () => {
            const existing = createFlowConnection('table1', 'py1', OPEN_PORT, 'py1_python-in');
            setUp([existing]);

            component.onReassignConnection({
                connectionId: existing.id,
                endpoint: 'target',
                nextTargetId: 'py2_python-in',
            } as unknown as FReassignConnectionEvent);

            expect(flowService.connections().map((connection) => connection.targetPortId)).toEqual(['py2_python-in']);
            expect(warning).not.toHaveBeenCalled();
        });
    });

    // DOM order is the paint order of the connections (a later one is drawn on top): the Foblex
    // connection host is not positioned, so a z-index on it would have no effect. These specs check the
    // order `sortedConnections` gives, through a stand-in template; they do not render the Foblex canvas.
    describe('connection paint order', () => {
        // Same width and row: an edge left to right runs forward, one right to left runs backward.
        const LEFT: GraphNoteModel = { ...noteNode(), id: 'left', position: { x: 0, y: 0 } };
        const RIGHT: GraphNoteModel = { ...noteNode(), id: 'right', position: { x: 600, y: 0 } };
        const OTHER: GraphNoteModel = { ...noteNode(), id: 'other', position: { x: 0, y: 600 } };
        const forward = (port: string) => createFlowConnection(LEFT.id, RIGHT.id, `left_${port}`, `right_${port}`);
        const backward = (port: string) => createFlowConnection(RIGHT.id, LEFT.id, `right_${port}`, `left_${port}`);

        let fixture: ComponentFixture<FlowGraphComponent>;

        function mountCanvas(connections: ConnectionModel[], edgeStatuses: Record<string, EdgeDiffStatus> | null) {
            const diffState: FlowDiffCanvasState | null = edgeStatuses && {
                nodes: new Map(
                    [LEFT, RIGHT, OTHER].map((node) => [
                        node.id,
                        { status: 'unchanged', fields: [], missingReferences: [] },
                    ])
                ),
                connections: new Map(Object.entries(edgeStatuses)),
                versionOnlyPortIds: new Set(),
                currentOnlyRoutePortIds: new Set(),
                nodeIdByKey: new Map(),
            };
            fixture = mount(
                edgeStatuses !== null,
                { nodes: [LEFT, RIGHT, OTHER], connections },
                () =>
                    // The node and connection loops of the real template with their hover bindings, without
                    // the Foblex canvas jsdom cannot lay out.
                    TestBed.overrideComponent(FlowGraphComponent, {
                        set: {
                            template: `<f-flow #flowHost><f-minimap></f-minimap></f-flow>
                                @for (node of flowService.nodes(); track node.id) {
                                    <app-flow-base-node
                                        [attr.data-node-id]="node.id"
                                        (mouseenter)="hoveredNodeId.set(node.id)"
                                    ></app-flow-base-node>
                                }
                                @for (connection of sortedConnections(); track connection.id) {
                                    <f-connection
                                        [attr.data-connection-id]="connection.id"
                                        (mouseenter)="hoveredConnectionId.set(connection.id)"
                                    ></f-connection>
                                }`,
                        },
                    }),
                true,
                true,
                diffState
            );
        }

        function hover(selector: string): void {
            fixture.detectChanges();
            (fixture.nativeElement as HTMLElement).querySelector(selector)!.dispatchEvent(new MouseEvent('mouseenter'));
        }

        function paintOrder(): string[] {
            fixture.detectChanges();
            return Array.from(
                (fixture.nativeElement as HTMLElement).querySelectorAll('f-connection'),
                (connection) => connection.getAttribute('data-connection-id')!
            );
        }

        it('draws a backward edge over a forward one in the live editor', () => {
            mountCanvas([backward('a'), forward('b')], null);

            expect(paintOrder()).toEqual([forward('b').id, backward('a').id]);
        });

        it('draws an edge a restore removes under the added and unchanged ones, even a backward one', () => {
            mountCanvas([forward('added'), forward('unchanged'), forward('removed'), backward('removed-back')], {
                [forward('added').id]: 'added',
                [forward('unchanged').id]: 'unchanged',
                [forward('removed').id]: 'deleted',
                [backward('removed-back').id]: 'deleted',
            });

            expect(paintOrder()).toEqual([
                forward('removed').id,
                backward('removed-back').id,
                forward('added').id,
                forward('unchanged').id,
            ]);
        });

        it('lifts an edge a restore removes to the top while it is hovered', () => {
            mountCanvas([forward('removed'), forward('added')], {
                [forward('removed').id]: 'deleted',
                [forward('added').id]: 'added',
            });

            hover(`f-connection[data-connection-id="${forward('removed').id}"]`);

            expect(paintOrder()).toEqual([forward('added').id, forward('removed').id]);
        });

        it('lifts the edges of a hovered node, removed ones included, over the other edges', () => {
            const unrelated = createFlowConnection(OTHER.id, RIGHT.id, 'other_c', 'right_c');
            mountCanvas([forward('removed'), unrelated], {
                [forward('removed').id]: 'deleted',
                [unrelated.id]: 'added',
            });

            hover(`app-flow-base-node[data-node-id="${LEFT.id}"]`);

            expect(paintOrder()).toEqual([unrelated.id, forward('removed').id]);
        });
    });

    // The flow page's own spec stands in a stub for this canvas, so the wire routing that runs when
    // the canvas opens a flow can only be reached here. The page's part of the load and of the save is
    // repeated as it does it: the canvas model built from the graph is both the live flow and the saved
    // baseline, and a save diffs the live flow against the model built from the graph last loaded.
    describe('opening a flow saved before node sizes came from the frontend', () => {
        // Hand-placed bends that met the agent's right port while the agent was stored 900x40 at
        // (0, 0): the port sat at (905, 20). The task at (1300, 400) has its left port at (1295, 430).
        const HAND_PLACED_BENDS = [
            { x: 1100, y: 20 },
            { x: 1100, y: 430 },
        ];
        const WIRE_ID = 1;

        function graphWithOutdatedAgentSize(): GraphDto {
            return {
                ...liveGraph,
                agent_node_list: [
                    {
                        ...liveAgent,
                        metadata: {
                            position: { x: 0, y: 0 },
                            color: '#ff0000',
                            icon: 'ti ti-bug',
                            size: { width: 900, height: 40 },
                        },
                    },
                ],
                task_node_list: [
                    { ...liveTask, metadata: { position: { x: 1300, y: 400 }, color: '#00ff00', icon: 'ti ti-x' } },
                ],
                edge_list: [
                    {
                        id: WIRE_ID,
                        graph: 1,
                        start_node_id: liveAgent.id,
                        end_node_id: liveTask.id,
                        metadata: { waypoints: HAND_PLACED_BENDS },
                    },
                ],
            };
        }

        function open(graph: GraphDto): void {
            const loadedFlow = buildFlowModelFromGraphDto(graph);
            mount(false, loadedFlow, () => {
                TestBed.inject(FlowService).setFlow(loadedFlow);
                TestBed.inject(SavedFlowStateService).setSavedFlow(cloneFlowState(loadedFlow));
            });
        }

        function save(graph: GraphDto): Record<string, unknown> {
            const previous = buildFlowModelFromGraphDto(graph);
            const flowToSave = clearStaleIds(previous, TestBed.inject(FlowService).getFlowState());
            const idMap = buildUuidToBackendIdMap(flowToSave.nodes);
            return buildBulkSavePayload(
                graph.id,
                getNodeDiff(previous, flowToSave),
                getConnectionDiff(previous, flowToSave, idMap),
                flowToSave,
                idMap,
                graph.save_version
            );
        }

        /** The graph as the backend holds it after the save: every row written takes the metadata it was sent. */
        function withSavedRows(graph: GraphDto, payload: Record<string, unknown>): GraphDto {
            const sentMetadata = (listKey: string) =>
                new Map(
                    (payload[listKey] as { id?: number; metadata?: Record<string, unknown> }[]).map((row) => [
                        row.id,
                        row.metadata,
                    ])
                );
            const sentAgents = sentMetadata('agent_node_list');
            const sentEdges = sentMetadata('edge_list');
            return {
                ...graph,
                agent_node_list: graph.agent_node_list!.map((row) => ({
                    ...row,
                    metadata: sentAgents.get(row.id) ?? row.metadata,
                })),
                edge_list: graph.edge_list.map((row) => ({ ...row, metadata: sentEdges.get(row.id) ?? row.metadata })),
            };
        }

        function hasUnsavedChanges(): boolean {
            return TestBed.inject(SavedFlowStateService).hasUnsavedChanges();
        }

        it('does not report the flow as changed once its wires are routed', () => {
            open(graphWithOutdatedAgentSize());

            expect(hasUnsavedChanges()).toBe(false);
        });

        it('still does not report it as changed when reopened after the agent was edited and saved', () => {
            const graph = graphWithOutdatedAgentSize();
            open(graph);
            const flowService = TestBed.inject(FlowService);
            const agent = flowService.nodes().find((node) => node.type === NodeType.AGENT)!;
            flowService.updateNode({ ...agent, node_name: 'Researcher' });

            const payload = save(graph);
            // The save drops the agent's stored size, so on reopening nothing marks it as outdated.
            expect(payload['agent_node_list']).toEqual([
                expect.objectContaining({ id: liveAgent.id, metadata: { position: { x: 0, y: 0 } } }),
            ]);
            TestBed.resetTestingModule();
            open(withSavedRows(graph, payload));

            expect(hasUnsavedChanges()).toBe(false);
        });
    });
});

describe('FlowGraphComponent and the Online state of trigger nodes', () => {
    // The canvas only says a flow was opened; the trigger nodes of the flow then ask for the list.
    function listRequests(): number {
        TestBed.inject(WebhookTriggerStatesStorageService).load();
        const requests = TestBed.inject(HttpTestingController).match(
            (request) => request.method === 'GET' && request.url.endsWith('webhook-triggers/')
        );
        requests.forEach((request) => request.flush({ results: [] }));
        return requests.length;
    }

    it('lists the triggers again for each flow opened in the canvas, once', () => {
        const fixture = mount(false, { nodes: [createStartNode()], connections: [] });
        fixture.componentRef.setInput('currentFlowId', 1);
        fixture.detectChanges();
        expect(listRequests()).toBe(1);
        expect(listRequests()).toBe(0);

        // The page keeps the canvas and binds the next flow it opens.
        fixture.componentRef.setInput('currentFlowId', 2);
        fixture.detectChanges();

        expect(listRequests()).toBe(1);
        expect(listRequests()).toBe(0);
    });

    it('lists them again when a canvas is created for a flow (the editor opened, a preview left)', () => {
        mount(false, { nodes: [createStartNode()], connections: [] });
        expect(listRequests()).toBe(1);
        expect(listRequests()).toBe(0);

        const nextCanvas = TestBed.createComponent(FlowGraphComponent);
        nextCanvas.componentRef.setInput('flowState', { nodes: [createStartNode()], connections: [] });
        nextCanvas.detectChanges();

        expect(listRequests()).toBe(1);
    });

    it('lists nothing after the canvas is gone when a trigger changes elsewhere, and once for the next canvas', () => {
        const fixture = mount(false, { nodes: [createStartNode()], connections: [] });
        expect(listRequests()).toBe(1);

        fixture.destroy();
        // E.g. a trigger switched under Settings > Webhook Triggers.
        TestBed.inject(WebhookTriggerService).changed$.next();
        expect(listRequests()).toBe(0);

        const nextCanvas = TestBed.createComponent(FlowGraphComponent);
        nextCanvas.componentRef.setInput('flowState', { nodes: [createStartNode()], connections: [] });
        nextCanvas.detectChanges();

        expect(listRequests()).toBe(1);
        expect(listRequests()).toBe(0);
    });
});
