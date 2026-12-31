import { Dialog } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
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
    FFlowComponent,
    FFlowModule,
    FNodeDirective,
    FReassignConnectionEvent,
    FZoomDirective,
} from '@foblex/flow';
import { HasPermissionDirective } from '@shared/directives';
import { ActionCode, NodeType, ResourceCode, ShortcutSettings } from '@shared/models';
import { DefaultModelsStorageService, SecretsStorageService } from '@shared/services';
import { SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { EMPTY, of } from 'rxjs';

import { GetGraphLightRequest, GraphDto } from '../../features/flows/models/graph.model';
import { PermissionRequirement, PermissionsService } from '../../services/auth/permissions.service';
import { ProfileService } from '../../services/auth/profile.service';
import { ToastService } from '../../services/notifications';
import { provideLoadedExecutionTimeoutLimits } from '../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { NodePanelShellComponent } from '../components/node-panels/node-panel-shell/node-panel-shell.component';
import { ScheduleTriggerNodePanelComponent } from '../components/node-panels/schedule-trigger-node-panel/schedule-trigger-node-panel.component';
import { provideFlowFiles } from '../components/node-panels/shared/node-flow-files-field/node-flow-files-field.testing';
import { MouseTrackerDirective } from '../core/directives/mouse-tracker.directive';
import { WaypointTooltipDirective } from '../core/directives/waypoint-tooltip.directive';
import { generatePortsForClassificationDecisionTableNode, generatePortsForNode } from '../core/helpers/helpers';
import { AgentNodeTaskWrite } from '../core/models/agent-node.model';
import { ConditionGroup } from '../core/models/decision-table.model';
import { FlowModel } from '../core/models/flow.model';
import { FlowFilePermission } from '../core/models/flow-files.model';
import {
    AgentNodeModel,
    ClassificationDecisionTableNodeModel,
    GraphNoteModel,
    HumanApprovalNodeModel,
    NodeModel,
    ScheduleTriggerNodeModel,
    SubGraphNodeModel,
} from '../core/models/node.model';
import { PythonNode } from '../core/models/python-node.model';
import { FLOW_EDITOR_PREVIEW } from '../core/providers/flow-editor-preview.token';
import { ClipboardService } from '../services/clipboard.service';
import { FlowService } from '../services/flow.service';
import { FlowFileAccessStore } from '../services/flow-file-access.store';
import { HIDDEN_REFERENCES_MESSAGE, HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE } from '../services/flow-readonly.service';
import { NodeAuthorshipStore } from '../services/node-authorship.store';
import { SavedFlowStateService } from '../services/saved-flow-state.service';
import { SidePanelService } from '../services/side-panel.service';
import { UndoRedoService } from '../services/undo-redo.service';
import { VersionPreviewNodeAuthorshipStore } from '../services/version-preview-node-authorship.store';
import { VisibleReferencesStore } from '../services/visible-references.store';
import { createFlowConnection } from '../utils/connection.factory';
import { FlowDiffCanvasState, UnionNodeDiffState } from '../utils/diff';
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
import { liveAgent, liveDecisionTable, liveGraph, livePython, liveTask } from '../utils/testing/live-graph.fixture';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../utils/testing/permissions.fixture';
import { FlowGraphComponent } from './flow-graph.component';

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

/** The paste toast for picks the target flow can't honour (provisional text). */
const DROPPED_FILE_PICKS_PASTE_TEXT =
    "Some file picks were not pasted: this flow doesn't have those files or you can't use them.";

/** The refusal of a move between flows that would cut file access or grant access the reader lacks (provisional text). */
const MOVE_REFUSAL_TEXT = "Can't move: the nodes would lose file access, or you don't hold the file access they need.";

let usableSecretIds = new Set<number>();

/** The secrets the canvas judges pasted code by: loaded without a request, only those ids are usable. */
const usableSecretsProvider = {
    provide: SecretsStorageService,
    useValue: { getSecrets: () => of([]), canUseSecret: (id: number) => usableSecretIds.has(id) },
};
function pythonNode(id: string, position: { x: number; y: number } = { x: 400, y: 0 }): NodeModel {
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

function selectOnCanvas(component: FlowGraphComponent, nodeIds: string[]): void {
    component['fFlowComponent'] = {
        getSelection: () => ({ fNodeIds: nodeIds, fGroupIds: [], fConnectionIds: [] }),
    } as unknown as FlowGraphComponent['fFlowComponent'];
}

// The real template pulls in the whole Foblex canvas, which jsdom cannot lay out, so the class
// is mounted with plain stand-ins for the canvas host and its minimap. A test whose handler
// reaches the Foblex canvas replaces `fFlowComponent` with a fake for just the calls it makes.
function mount(
    isPreview: boolean,
    flowState: FlowModel,
    options: {
        canUpdateFlows?: boolean;
        canRunFlows?: boolean;
        diffState?: FlowDiffCanvasState | null;
        beforeCreate?: () => void;
    } = {}
): ComponentFixture<FlowGraphComponent> {
    const { canUpdateFlows = true, canRunFlows = true, diffState = null, beforeCreate = () => undefined } = options;
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            provideLoadedExecutionTimeoutLimits(),
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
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

    it('changes nothing in a version preview, but copies the selection for pasting into the live flow', () => {
        const component = mount(true, {
            nodes: [createStartNode(), noteNode()],
            connections: [],
            storageFilePermissions: [],
        }).componentInstance;
        const flowService = TestBed.inject(FlowService);
        vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
        const flowBefore = flowService.getFlowState();
        const note = flowService.nodes().find((node) => node.id === 'note-1') as NodeModel;
        const saved: FlowModel[] = [];
        component.save.subscribe((flow) => saved.push(flow));
        selectOnCanvas(component, ['note-1']);
        // The Domain window closes with changed variables; a preview must not take them.
        (TestBed.inject(Dialog) as unknown as { open: ReturnType<typeof vi.fn> }).open.mockReturnValue({
            closed: of({ variables: { changed: true } }),
        });

        component.onDomainClick();
        component.onContextMenu(new MouseEvent('contextmenu'));
        component.onAddNodeFromContextMenu({ type: NodeType.PYTHON });
        component.onCopy();
        component.onPaste();
        component.onDelete();
        component.onDeleteNode(note);
        component.onDeleteConnection(new MouseEvent('click'), 'any-connection');
        component.onNodePanelSaved({ ...note, node_name: 'changed' });
        component.onNodePanelAutosaved({ ...note, node_name: 'changed' });
        component.emitSave();

        expect(flowService.getFlowState()).toBe(flowBefore);
        expect(TestBed.inject(UndoRedoService).canUndo()).toBe(false);
        expect(saved).toEqual([]);
        expect(
            TestBed.inject(ClipboardService)
                .getClipboardData()
                ?.nodes.map((node) => node.id)
        ).toEqual(['note-1']);
    });

    it('blocks paste and delete for a Viewer (no Flows:Update) in the live editor, and still copies', () => {
        const component = mount(
            false,
            { nodes: [createStartNode(), noteNode()], connections: [], storageFilePermissions: [] },
            { canUpdateFlows: false }
        ).componentInstance;
        const flowService = TestBed.inject(FlowService);
        vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
        const flowBefore = flowService.getFlowState();
        selectOnCanvas(component, ['note-1']);

        component.onCopy();
        component.onPaste();
        component.onDelete();

        expect(flowService.getFlowState()).toBe(flowBefore);
        expect(
            TestBed.inject(ClipboardService)
                .getClipboardData()
                ?.nodes.map((node) => node.id)
        ).toEqual(['note-1']);
    });

    it('does not replay an earlier full-save request when the canvas is re-created', () => {
        // A save requested while an earlier canvas instance was alive.
        const fixture = mount(
            false,
            { nodes: [createStartNode()], connections: [], storageFilePermissions: [] },
            { beforeCreate: () => TestBed.inject(SidePanelService).requestFullSave() }
        );
        const saved: FlowModel[] = [];
        fixture.componentInstance.save.subscribe((flow) => saved.push(flow));
        TestBed.tick();
        expect(saved).toEqual([]);

        // Requests made after creation still save.
        TestBed.inject(SidePanelService).requestFullSave();
        fixture.detectChanges();
        TestBed.tick();
        expect(saved).toHaveLength(1);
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
                { nodes: [createStartNode(), noteNode()], connections: [], storageFilePermissions: [] },
                options
            );
            TestBed.tick();
            flowService = TestBed.inject(FlowService);
            vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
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

        function hoverCanvasAt(clientX: number, clientY: number): void {
            canvasHost().dispatchEvent(new PointerEvent('pointermove', { bubbles: true, clientX, clientY }));
        }

        function press(init: KeyboardEventInit): void {
            window.dispatchEvent(new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init }));
        }

        function pressShiftA(): void {
            press({ code: 'KeyA', key: 'A', shiftKey: true });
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

        it('adds no trigger node for a user who may edit but not run flows, but still adds other nodes', () => {
            setUp({ canRunFlows: false });
            hoverCanvasAt(400, 300);

            press({ code: 'KeyS', key: 'S', shiftKey: true });
            expect(addedNodes()).toEqual([]);

            pressShiftA();
            expect(addedNodes().map((node) => [node.type, node.position])).toEqual([
                [NodeType.AGENT, { x: 400, y: 300 }],
            ]);
        });

        it('adds no second End node with Shift+E', () => {
            setUp();
            hoverCanvasAt(400, 300);
            pressShiftE();

            pressShiftE();

            expect(addedNodes().map((node) => node.type)).toEqual([NodeType.END]);
        });

        it.each([
            ['the flow is read-only for this user', { canUpdateFlows: false }],
            ['the canvas shows a version preview', { isPreview: true }],
        ])('adds nothing when %s', (_label, options) => {
            setUp(options);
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

        describe('a new classification decision table', () => {
            function pressShiftC(): void {
                press({ code: 'KeyC', key: 'C', shiftKey: true });
            }

            function orgDefaultsLoaded(cdtDefault: number | null): void {
                TestBed.inject(DefaultModelsStorageService).updateModelsInStorage({
                    id: 1,
                    agent_llm_config: null,
                    flow_assistant_llm_config: null,
                    cdt_llm_config: cdtDefault,
                    embedding_config: null,
                });
            }

            /** What an added node is, where it is, and the Default LLM a table starts with. */
            function added(): unknown[] {
                return addedNodes().map((node) => {
                    const table = (node as ClassificationDecisionTableNodeModel).data.table;
                    return [
                        node.type,
                        node.position,
                        {
                            default_llm_config: table.default_llm_config,
                            use_default_llm_config: table.use_default_llm_config,
                        },
                    ];
                });
            }

            it.each([
                {
                    case: 'has a default',
                    cdtDefault: 6,
                    defaultLlm: { default_llm_config: null, use_default_llm_config: true },
                },
                {
                    case: 'has none',
                    cdtDefault: null,
                    defaultLlm: { default_llm_config: null, use_default_llm_config: false },
                },
            ])('starts on the organization default only when the organization $case', ({ cdtDefault, defaultLlm }) => {
                setUp({ beforeCreate: () => orgDefaultsLoaded(cdtDefault) });
                hoverCanvasAt(400, 300);

                pressShiftC();

                expect(added()).toEqual([[NodeType.CLASSIFICATION_TABLE, { x: 400, y: 300 }, defaultLlm]]);
            });

            it.each([{ forcedReload: false }, { forcedReload: true }])(
                'waits for defaults still loading, then adds the table on the default where the pointer was (a forced reload emptying the cache before it is created: $forcedReload)',
                ({ forcedReload }) => {
                    setUp();
                    const storage = TestBed.inject(DefaultModelsStorageService);
                    const http = TestBed.inject(HttpTestingController);
                    if (forcedReload) {
                        // Answered before the table's own wait: a forced reload (the flow page sends one) marks the
                        // cache outdated after the defaults arrived but before the table is created.
                        storage.loadDefaultModels().subscribe(() => storage.reloadDefaultModels().subscribe());
                    }
                    hoverCanvasAt(400, 300);

                    pressShiftC();
                    expect(added()).toEqual([]);
                    hoverCanvasAt(100, 100);
                    http.expectOne((request) => request.url.endsWith('default-models/')).flush({
                        id: 1,
                        agent_llm_config: null,
                        flow_assistant_llm_config: null,
                        cdt_llm_config: 6,
                        embedding_config: null,
                    });
                    if (forcedReload) {
                        expect(storage.isDefaultModelsLoaded()).toBe(false);
                        http.expectOne((request) => request.url.endsWith('default-models/'));
                    }

                    expect(added()).toEqual([
                        [
                            NodeType.CLASSIFICATION_TABLE,
                            { x: 400, y: 300 },
                            { default_llm_config: null, use_default_llm_config: true },
                        ],
                    ]);
                }
            );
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
                                // Read for the flow settings: nobody signed in, so the defaults apply.
                                currentUserSignal: signal(null),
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

            it('adds a Subgraph node for the flow of the pressed key where the pointer is, as the Flows tab does', () => {
                setUpWithShortcuts();
                hoverCanvasAt(400, 300);

                pressAltDigit(1);
                hoverCanvasAt(100, 600);
                pressAltDigit(2);

                expect(addedNodes().map((node) => [node.type, node.data, node.position])).toEqual([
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

            it('adds a subflow node that runs inside the parent session', () => {
                setUpWithShortcuts();
                hoverCanvasAt(400, 300);

                pressAltDigit(1);

                expect(addedNodes().map((node) => (node as SubGraphNodeModel).separate_session)).toEqual([false]);
            });

            it.each([
                ['a flow the user cannot see', 3, {}],
                ['the flow being edited', 4, {}],
                ['a read-only flow', 1, { canUpdateFlows: false }],
            ])('adds nothing for %s', (_case, digit, options) => {
                setUpWithShortcuts(options);
                hoverCanvasAt(400, 300);

                pressAltDigit(digit);

                expect(addedNodes()).toEqual([]);
            });
        });
    });

    describe('moving the selected nodes with the arrow keys', () => {
        let fixture: ComponentFixture<FlowGraphComponent>;

        function setUp(options: { canUpdateFlows?: boolean; canRunFlows?: boolean }): void {
            fixture = mount(
                false,
                {
                    nodes: [createStartNode(), noteNode(), scheduleTriggerNode()],
                    connections: [],
                    storageFilePermissions: [],
                },
                options
            );
            vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
            const fake = {
                transform: { position: { x: 100, y: 100 }, scaledPosition: { x: 0, y: 0 }, scale: 1 },
                getPosition(): { x: number; y: number } {
                    return fake.transform.position;
                },
                redraw: (): void => undefined,
                emitCanvasChangeEvent: (): void => undefined,
            };
            fixture.componentInstance['fCanvasComponent'] = fake as unknown as FlowGraphComponent['fCanvasComponent'];
            fixture.componentInstance['selectionManager'].selectedNodeIds.set(['note-1', 'schedule-1']);
        }

        function positionOf(nodeId: string): { x: number; y: number } | undefined {
            return fixture.debugElement.injector
                .get(FlowService)
                .nodes()
                .find((node) => node.id === nodeId)?.position;
        }

        function pressArrowRight(): void {
            document.body.dispatchEvent(
                new KeyboardEvent('keydown', { code: 'ArrowRight', key: 'ArrowRight', bubbles: true, cancelable: true })
            );
        }

        it('moves nothing in a read-only flow', () => {
            setUp({ canUpdateFlows: false });

            pressArrowRight();

            expect([positionOf('note-1'), positionOf('schedule-1')]).toEqual([
                { x: 200, y: 0 },
                { x: 0, y: 400 },
            ]);
        });

        it('moves the other selected nodes but leaves a trigger node in place without Use', () => {
            setUp({ canRunFlows: false });

            pressArrowRight();

            expect([positionOf('note-1'), positionOf('schedule-1')]).toEqual([
                { x: 220, y: 0 },
                { x: 0, y: 400 },
            ]);
        });
    });

    it('copies from a version diff only the version part: no node or edge a restore removes, a table at its version size', () => {
        const keptNote = noteNode();
        const removedNote: GraphNoteModel = { ...noteNode(), id: 'note-removed', position: { x: 600, y: 0 } };
        const otherNote: GraphNoteModel = { ...noteNode(), id: 'note-2', position: { x: 0, y: 400 } };
        const keptEdge = createFlowConnection(keptNote.id, otherNote.id, 'note-1_a', 'note-2_a');
        const removedEdge = createFlowConnection(keptNote.id, otherNote.id, 'note-1_b', 'note-2_b');
        // One condition group: 240 high in the version; the diff canvas grew it by a removed route's row.
        const grownTable = { ...mapDecisionTableNodeToModel(liveDecisionTable), size: { width: 330, height: 300 } };
        const unchanged = { status: 'unchanged' as const, fields: [], missingReferences: [] };
        const component = mount(
            true,
            {
                nodes: [keptNote, otherNote, grownTable, removedNote],
                connections: [keptEdge, removedEdge],
                storageFilePermissions: [],
            },
            {
                diffState: {
                    nodes: new Map<string, UnionNodeDiffState>([
                        [keptNote.id, unchanged],
                        [otherNote.id, unchanged],
                        [grownTable.id, { status: 'changed', fields: [], missingReferences: [] }],
                        [removedNote.id, { status: 'deleted', fields: [], missingReferences: [] }],
                    ]),
                    connections: new Map([
                        [keptEdge.id, 'unchanged'],
                        [removedEdge.id, 'deleted'],
                    ]),
                    versionOnlyPortIds: new Set(),
                    currentOnlyRoutePortIds: new Set(),
                    nodeIdByKey: new Map(),
                },
            }
        ).componentInstance;
        vi.spyOn(TestBed.inject(ToastService), 'info').mockImplementation(() => undefined);
        selectOnCanvas(component, [keptNote.id, otherNote.id, grownTable.id, removedNote.id]);

        component.onCopy();

        const copied = TestBed.inject(ClipboardService).getClipboardData()!;
        expect(copied.nodes.map((node) => node.id).sort()).toEqual([keptNote.id, otherNote.id, grownTable.id].sort());
        expect(copied.connections.map((connection) => connection.id)).toEqual([keptEdge.id]);
        expect(copied.nodes.find((node) => node.id === grownTable.id)?.size).toEqual({ width: 330, height: 240 });
    });

    describe('on the real canvas, with the user permissions', () => {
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

        let fixture: ComponentFixture<FlowGraphComponent>;
        let flowService: FlowService;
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
                    provideLoadedExecutionTimeoutLimits(),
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
            TestBed.overrideComponent(ScheduleTriggerNodePanelComponent, { set: { template: '', imports: [] } });
            grantPermissions({ [ResourceCode.Flows]: flowActions });
            const toast = TestBed.inject(ToastService);
            vi.spyOn(toast, 'info').mockImplementation(() => undefined);
            warning = vi.spyOn(toast, 'warning').mockImplementation(() => undefined);
            vi.spyOn(toast, 'success').mockImplementation(() => undefined);
            flowService = TestBed.inject(FlowService);
            fixture = TestBed.createComponent(FlowGraphComponent);
            fixture.componentRef.setInput('flowState', { nodes, connections: [], storageFilePermissions: [] });
            fixture.componentRef.setInput('currentFlowId', 3);
            fixture.detectChanges();
            return fixture.componentInstance;
        }

        function flowNode(id: string): NodeModel | undefined {
            return flowService.nodes().find((node) => node.id === id);
        }

        function child(selector: string): DebugElement {
            return fixture.debugElement.query(By.css(selector));
        }

        function flowElement(): DebugElement {
            return fixture.debugElement.query(By.css('f-flow'));
        }

        function pressShortcut(key: string): void {
            document.body.dispatchEvent(
                new KeyboardEvent('keydown', { key, code: `Key${key.toUpperCase()}`, ctrlKey: true, bubbles: true })
            );
            fixture.detectChanges();
        }

        /** Copies and pastes the given nodes; returns the nodes the paste added. */
        async function copyPaste(nodeIds: string[]): Promise<NodeModel[]> {
            // A rubber-band selection needs layout, which jsdom lacks: Foblex reports it as the user made it.
            vi.spyOn(flowElement().injector.get(FFlowComponent), 'getSelection').mockReturnValue({
                fNodeIds: nodeIds,
                fGroupIds: [],
                fConnectionIds: [],
            });
            pressShortcut('c');
            pressShortcut('v');
            // The paste selects the new nodes once they are on the canvas.
            await new Promise((resolve) => setTimeout(resolve, 0));
            return flowService.nodes().filter((node) => !nodeIds.includes(node.id));
        }

        it.each([
            { user: 'may update and run flows', flowActions: FLOW_ACTIONS_WITH_USE, blocked: false },
            { user: 'may update but not run flows', flowActions: FLOW_ACTIONS_WITHOUT_USE, blocked: true },
        ])('lets a user who $user change trigger nodes only with Use', async ({ flowActions, blocked }) => {
            mountCanvas(flowActions);
            const canvasTrigger = fixture.debugElement
                .queryAll(By.directive(FNodeDirective))
                .find((element) => element.injector.get(FNodeDirective).fId() === 'schedule-1')!;

            const pasted = await copyPaste(['note-1', 'schedule-1']);
            expect(pasted.map((node) => node.type).sort()).toEqual(
                blocked ? [NodeType.NOTE] : [NodeType.NOTE, NodeType.SCHEDULE_TRIGGER].sort()
            );

            canvasTrigger.triggerEventHandler('fNodePositionChange', { x: 600, y: 600 });
            expect(flowNode('schedule-1')!.position).toEqual(blocked ? { x: 0, y: 400 } : { x: 600, y: 600 });

            child('app-node-panel-shell').triggerEventHandler('save', {
                ...scheduleTriggerNode(),
                node_name: 'Saved name',
            });
            expect(flowNode('schedule-1')!.node_name).toBe(blocked ? 'Schedule #1' : 'Saved name');

            flowElement().triggerEventHandler(
                'contextmenu',
                new MouseEvent('contextmenu', { clientX: 40, clientY: 40 })
            );
            fixture.detectChanges();
            child('app-flow-graph-context-menu').triggerEventHandler('nodeSelected', {
                type: NodeType.WEBHOOK_TRIGGER,
            });
            expect(flowService.nodes().filter((node) => node.type === NodeType.WEBHOOK_TRIGGER).length).toBe(
                blocked ? 0 : 1
            );
        });

        it.each([
            { case: 'a node whose code reads a secret the user may not use', usable: [], pasted: ['python-plain'] },
            {
                case: 'a node whose code reads a secret the user may use',
                usable: [7],
                pasted: ['python-guarded', 'python-plain'],
            },
        ])('pastes only the nodes the user may copy: $case', async ({ usable, pasted }) => {
            usableSecretIds = new Set(usable);
            const guarded = { ...pythonNode('python-guarded', { x: 0, y: 0 }), data: { secret_ids: [7] } };
            mountCanvas(FLOW_ACTIONS_WITH_USE, [pythonNode('python-plain'), guarded as unknown as NodeModel]);

            const pastedNodes = await copyPaste(['python-plain', 'python-guarded']);
            expect(pastedNodes.map((node) => node.node_name).sort()).toEqual(pasted);
        });

        describe.each([
            { user: 'may update and run flows', flowActions: FLOW_ACTIONS_WITH_USE, blocked: false },
            { user: 'may update but not run flows', flowActions: FLOW_ACTIONS_WITHOUT_USE, blocked: true },
        ])('a Human approval node, for a user who $user', ({ flowActions, blocked }) => {
            let human: HumanApprovalNodeModel;

            beforeEach(() => {
                human = mapGraphDtoToFlowModel(liveGraph).nodes.find(
                    (node): node is HumanApprovalNodeModel => node.type === NodeType.HUMAN_APPROVAL
                )!;
                mountCanvas(flowActions, [pythonNode('python-plain'), human]);
                // Picking approvers also needs Members:Read; granted so Flows:Use alone decides here.
                grantPermissions({ [ResourceCode.Flows]: flowActions, [ResourceCode.Memberships]: [ActionCode.Read] });
            });

            function humanNodeCount(): number {
                return flowService.nodes().filter((node) => node.type === NodeType.HUMAN_APPROVAL).length;
            }

            it(`is pasted only with Use, and a refused paste says it skipped the Human approval node: blocked ${blocked}`, async () => {
                const warning = vi.mocked(TestBed.inject(ToastService).warning);

                const pasted = await copyPaste(['python-plain', human.id]);

                expect(pasted.map((node) => node.type).sort()).toEqual(
                    blocked ? [NodeType.PYTHON] : [NodeType.HUMAN_APPROVAL, NodeType.PYTHON]
                );
                expect(warning).toHaveBeenCalledTimes(blocked ? 1 : 0);
                if (blocked) {
                    expect(warning.mock.calls[0][0]).toMatch(/1 Human approval node was not pasted/);
                }
            });

            it(`is added from the context menu only with Use: blocked ${blocked}`, () => {
                flowElement().triggerEventHandler(
                    'contextmenu',
                    new MouseEvent('contextmenu', { clientX: 40, clientY: 40 })
                );
                fixture.detectChanges();
                child('app-flow-graph-context-menu').triggerEventHandler('nodeSelected', {
                    type: NodeType.HUMAN_APPROVAL,
                });

                expect(humanNodeCount()).toBe(blocked ? 1 : 2);
            });

            it(`is refused with the reason when dropped on the canvas only without Use: blocked ${blocked}`, () => {
                const info = vi.mocked(TestBed.inject(ToastService).info);

                flowElement().triggerEventHandler('fCreateNode', {
                    data: { ...human, id: 'dropped-human', backendId: null },
                    rect: { x: 800, y: 800 },
                });

                expect(flowNode('dropped-human')).toBeUndefined();
                expect(humanNodeCount()).toBe(1);
                expect(info.mock.calls.some(([message]) => message === HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE)).toBe(
                    blocked
                );
            });

            it(`is extracted with a selection into a subflow only with Use: blocked ${blocked}`, () => {
                const component = fixture.componentInstance;
                const info = vi.mocked(TestBed.inject(ToastService).info);
                const extracted: Set<string>[] = [];
                component.extractToSubflow.subscribe((ids) => extracted.push(ids));

                flowElement().triggerEventHandler('fSelectionChange', { nodeIds: ['python-plain', human.id] });
                fixture.detectChanges();
                (fixture.nativeElement.querySelector('.extract-subflow-btn') as HTMLButtonElement).click();

                expect(extracted).toEqual(blocked ? [] : [new Set(['python-plain', human.id])]);
                expect(info.mock.calls.some(([message]) => message === HUMAN_APPROVAL_NODES_NEED_USE_MESSAGE)).toBe(
                    blocked
                );
            });

            it('keeps an existing node editable: its panel save lands on the canvas', () => {
                child('app-node-panel-shell').triggerEventHandler('save', {
                    ...human,
                    data: { ...human.data, message: 'Approve the refund of 50 EUR?' },
                });

                expect((flowNode(human.id) as HumanApprovalNodeModel).data.message).toBe(
                    'Approve the refund of 50 EUR?'
                );
            });
        });

        describe.each([
            { user: 'may update and run flows', flowActions: FLOW_ACTIONS_WITH_USE, blocked: false },
            { user: 'may update but not run flows', flowActions: FLOW_ACTIONS_WITHOUT_USE, blocked: true },
        ])('a trigger node, for a user who $user', ({ flowActions, blocked }) => {
            function canvasNode(id: string): DebugElement {
                return fixture.debugElement
                    .queryAll(By.directive(FNodeDirective))
                    .find((element) => element.injector.get(FNodeDirective).fId() === id)!;
            }

            function boxesOverlap(first: NodeModel, second: NodeModel): boolean {
                return (
                    first.position.x < second.position.x + second.size.width &&
                    second.position.x < first.position.x + first.size.width &&
                    first.position.y < second.position.y + second.size.height &&
                    second.position.y < first.position.y + first.size.height
                );
            }

            it(`keeps its place when a selection drag carries it along, and its size when resized: blocked ${blocked}`, () => {
                mountCanvas(flowActions);

                canvasNode('schedule-1').triggerEventHandler('fNodePositionChange', { x: 600, y: 600 });
                canvasNode('note-1').triggerEventHandler('fNodePositionChange', { x: 600, y: 0 });
                // Each gesture is a separate browser event, redrawn before the next one.
                fixture.detectChanges();
                canvasNode('schedule-1').triggerEventHandler('fNodeSizeChange', { width: 420, height: 260 });

                expect(flowNode('schedule-1')!.position).toEqual(blocked ? { x: 0, y: 400 } : { x: 600, y: 600 });
                expect(flowNode('note-1')!.position).toEqual({ x: 600, y: 0 });
                expect(flowNode('schedule-1')!.size).toEqual(
                    blocked ? { width: 200, height: 100 } : { width: 420, height: 260 }
                );
            });

            // Nothing in the app is a Foblex external item today, so a drop can only be refused, never add a node.
            it(`is refused when dropped on the canvas: blocked ${blocked}`, () => {
                mountCanvas(flowActions);

                flowElement().triggerEventHandler('fCreateNode', {
                    data: { ...scheduleTriggerNode(), id: 'dropped-schedule' },
                    rect: { x: 800, y: 800 },
                });

                expect(flowNode('dropped-schedule')).toBeUndefined();
            });

            it(`stays where it is on auto arrange only without Use: blocked ${blocked}`, () => {
                // The trigger node sits where auto arrange starts laying nodes out.
                const trigger = { ...scheduleTriggerNode(), position: { x: 100, y: 100 } };
                mountCanvas(flowActions, [
                    pythonNode('python-1', { x: 600, y: 0 }),
                    pythonNode('python-2', { x: 600, y: 300 }),
                    trigger,
                ]);
                const before = cloneFlowState(flowService.getFlowState());

                // Auto arrange animates, then reroutes the wires.
                vi.useFakeTimers();
                (fixture.nativeElement as HTMLElement)
                    .querySelector('app-svg-icon[icon="auto-arrange"]')!
                    .closest('button')!
                    .click();
                vi.advanceTimersByTime(1000);
                fixture.detectChanges();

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

            it(`is extracted with a selection into a subflow only with Use: blocked ${blocked}`, () => {
                const component = mountCanvas(flowActions);
                const extracted: Set<string>[] = [];
                component.extractToSubflow.subscribe((ids) => extracted.push(ids));

                flowElement().triggerEventHandler('fSelectionChange', { nodeIds: ['note-1', 'schedule-1'] });
                fixture.detectChanges();
                (fixture.nativeElement.querySelector('.extract-subflow-btn') as HTMLButtonElement).click();

                expect(extracted).toEqual(blocked ? [] : [new Set(['note-1', 'schedule-1'])]);
            });

            it(`takes an autosave from its panel only with Use: blocked ${blocked}`, () => {
                mountCanvas(flowActions);

                child('app-node-panel-shell').triggerEventHandler('autosave', {
                    ...scheduleTriggerNode(),
                    node_name: 'Autosaved name',
                });

                expect(flowNode('schedule-1')!.node_name).toBe(blocked ? 'Schedule #1' : 'Autosaved name');
            });

            it('can still be deleted', () => {
                mountCanvas(flowActions);

                canvasNode('schedule-1').triggerEventHandler('deleteClicked', flowNode('schedule-1'));

                expect(flowNode('schedule-1')).toBeUndefined();
            });
        });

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

            it('pastes an agent node without the inline surface rows of files the user has no access to, saying so', async () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [agentNode('agent-visible', 2, { x: 0, y: 0 }, [HIDDEN_FILE_ROW])]);

                const pasted = await copyAndPaste(['agent-visible']);

                expect(pasted.map((node) => (node as AgentNodeModel).data.inline_surface?.storage_items)).toEqual([[]]);
                expect(warning.mock.calls.map((call: unknown[]) => call[0])).toEqual([
                    "Some files of the agent's surface were not pasted: you don't have access to them.",
                ]);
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
                // The agents the flow page loaded: agents 9 and 10 are not among them.
                TestBed.inject(VisibleReferencesStore).load();
                TestBed.inject(HttpTestingController)
                    .expectOne((request) => request.url.endsWith('/agent-definitions/'))
                    .flush({ count: 1, next: null, previous: null, results: [{ id: 2, name: 'Researcher' }] });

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

            it('refuses the whole extract when one selected node picks a file the user has no access to: a move would cut it', () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [
                    pythonNode('python-plain', { x: 400, y: 0 }),
                    { ...pythonNode('python-files', { x: 0, y: 0 }), graphStorageFilePermissions: [null] },
                ]);
                const flowBefore = flowService.getFlowState();

                const extracted = extractSelection(['python-plain', 'python-files']);

                expect(extracted).toEqual([]);
                expect(flowService.getFlowState()).toBe(flowBefore);
                expect(warning.mock.calls.map((call: unknown[]) => call[0])).toEqual([MOVE_REFUSAL_TEXT]);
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

        describe('nodes with Flow files', () => {
            /** `reports/` with View and Edit; the reader holds only List and View on it. */
            const REPORTS_ROW: FlowFilePermission = {
                storage_file: 12,
                actions: ['read', 'update'],
                reference_names: { storage_file: 'reports/' },
            };

            /** The saved Python node 7 that picks `reports/`: locked for the reader, who lacks Edit on it. */
            function lockedPythonNode(): NodeModel {
                return {
                    ...pythonNode('python-locked', { x: 0, y: 0 }),
                    backendId: 7,
                    graphStorageFilePermissions: [12],
                } as NodeModel;
            }

            /** Gives the open flow `reports/` and loads the server's summary of it, as the editor does on opening flow 3. */
            function loadSummaryLockingThePythonNode(): void {
                flowService.setFlow({ ...flowService.getFlowState(), storageFilePermissions: [REPORTS_ROW] });
                TestBed.inject(FlowFileAccessStore).load(3);
                TestBed.inject(HttpTestingController)
                    .expectOne((request) => request.url.endsWith('graphs/3/storage-access-summary/'))
                    .flush({
                        storage_file_permissions: [
                            {
                                ...REPORTS_ROW,
                                entity_actions_allowed: ['list', 'read'],
                                used_by: [{ node_type: 'python_node', id: 7, node_name: 'python-locked' }],
                            },
                        ],
                        nodes: [
                            {
                                node_type: 'python_node',
                                id: 7,
                                node_name: 'python-locked',
                                is_file_access_locked: true,
                                surface_file_requests: [],
                            },
                        ],
                    });
                fixture.detectChanges();
            }

            function canvasNodeElement(id: string): DebugElement {
                return fixture.debugElement
                    .queryAll(By.directive(FNodeDirective))
                    .find((element) => element.injector.get(FNodeDirective).fId() === id)!;
            }

            function warningMessages(): unknown[] {
                return warning.mock.calls.map((call: unknown[]) => call[0]);
            }

            it('still moves and deletes a node locked for the reader', () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [lockedPythonNode()]);
                loadSummaryLockingThePythonNode();
                expect(TestBed.inject(FlowFileAccessStore).isNodeLocked(NodeType.PYTHON, 7)).toBe(true);

                canvasNodeElement('python-locked').triggerEventHandler('fNodePositionChange', { x: 600, y: 600 });
                fixture.detectChanges();
                expect(flowNode('python-locked')!.position).toEqual({ x: 600, y: 600 });

                canvasNodeElement('python-locked').triggerEventHandler('deleteClicked', flowNode('python-locked'));
                expect(flowNode('python-locked')).toBeUndefined();
            });

            it.each([
                { row: 'a row whose actions the reader all holds', pick: 12, pastedPicks: [12], warnings: [] },
                {
                    row: 'a row with an action the reader lacks',
                    pick: 22,
                    pastedPicks: [],
                    warnings: [DROPPED_FILE_PICKS_PASTE_TEXT],
                },
                { row: 'no row for the file', pick: 30, pastedPicks: [], warnings: [DROPPED_FILE_PICKS_PASTE_TEXT] },
            ])(
                'pastes a Python node copied in another flow keeping its pick only when this flow has $row',
                async ({ pick, pastedPicks, warnings }) => {
                    mountCanvas(FLOW_ACTIONS_WITH_USE, [noteNode()]);
                    // This flow's rows: `reports/` (12) the reader may pick, `budget.xlsx` (22) without their Edit.
                    provideFlowFiles();
                    // The clipboard outlives the flow it was filled in.
                    TestBed.inject(ClipboardService).setClipboardData({
                        nodes: [{ ...pythonNode('python-copied'), graphStorageFilePermissions: [pick] } as NodeModel],
                        connections: [],
                        boundingBox: { minX: 400, minY: 0 },
                    });

                    pressShortcut('v');
                    await new Promise((resolve) => setTimeout(resolve, 0));

                    const pasted = flowService.nodes().filter((node) => node.type === NodeType.PYTHON);
                    expect(pasted.map((node) => node.graphStorageFilePermissions)).toEqual([pastedPicks]);
                    expect(warningMessages()).toEqual(warnings);
                }
            );

            it('refuses to extract a node locked for the reader into a subflow, and changes nothing', () => {
                mountCanvas(FLOW_ACTIONS_WITH_USE, [lockedPythonNode()]);
                loadSummaryLockingThePythonNode();
                const flowBefore = flowService.getFlowState();
                const extracted: Set<string>[] = [];
                fixture.componentInstance.extractToSubflow.subscribe((ids) => extracted.push(ids));

                flowElement().triggerEventHandler('fSelectionChange', { nodeIds: ['python-locked'] });
                fixture.detectChanges();
                (
                    fixture.nativeElement.querySelector('button[aria-label="Extract to Subflow"]') as HTMLButtonElement
                ).click();

                expect(extracted).toEqual([]);
                expect(flowService.getFlowState()).toBe(flowBefore);
                expect(warningMessages()).toEqual([MOVE_REFUSAL_TEXT]);
            });
        });

        describe('file nodes, for a user without any Files permission', () => {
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
        });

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

        it('saves the flow while a trigger node panel is open for a user without Use, as the panel has nothing to commit', async () => {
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
                flowService.setNodeNumberFloor(20);
                const before = flowService.getFlowState();
                const file = new File(['{}'], 'nodes.json');
                vi.spyOn(HTMLInputElement.prototype, 'click').mockImplementation(function (this: HTMLInputElement) {
                    Object.defineProperty(this, 'files', { value: [file] });
                    this.dispatchEvent(new Event('change'));
                });
                child('app-flow-export-import-button').triggerEventHandler('import');
                const http = TestBed.inject(HttpTestingController);

                beforeResponse();
                http.expectOne((request) => request.url.endsWith('graphs/3/partial-import/')).flush({
                    content: importedContent,
                    summary: {},
                });
                // The import selects the new nodes and fits the canvas once they are on it.
                await new Promise((resolve) => setTimeout(resolve, 0));
                http.verify();
                return before;
            }

            it('adds the imported nodes unsaved and sends them, their edge and agent tasks as new rows on the next save', async () => {
                const before = await importNodes();

                const existingIds = new Set(before.nodes.map((node) => node.id));
                const imported = flowService.nodes().filter((node) => !existingIds.has(node.id));
                expect(imported.map((node) => [node.node_name, node.backendId, node.nodeNumber])).toEqual([
                    ['A', null, 21],
                    ['B', null, 22],
                    [liveAgent.node_name, null, 23],
                ]);

                const current = flowService.getFlowState();
                const idMap = buildUuidToBackendIdMap(current.nodes);
                const payload = buildBulkSavePayload(
                    3,
                    getNodeDiff(before, current),
                    getConnectionDiff(before, current, idMap),
                    current,
                    idMap,
                    1,
                    before
                );
                const [nodeA, nodeB] = imported;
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

            it('discards a response that arrives once the editor is locked for a save', async () => {
                const before = await importNodes(() => fixture.componentRef.setInput('isSaving', true));

                expect(flowService.nodes()).toEqual(before.nodes);
            });
        });
    });

    // A route-code output whose row has Continue on cannot be wired, by drawing a connection or by
    // dragging an existing one onto it.
    it('refuses to wire a Classification Decision Table route code whose row has Continue on', () => {
        const blockedPort = 'table1_decision-route-approve';
        const openPort = 'table1_decision-route-reject';
        const rule = (routeCode: string, continueFlag: boolean, order: number): ConditionGroup => ({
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
        });
        const rows = [rule('approve', true, 1), rule('reject', false, 2)];
        const table = {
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
        const component = mount(false, {
            nodes: [table, pythonNode('py1'), pythonNode('py2')],
            connections: [],
            storageFilePermissions: [],
        }).componentInstance;
        const flowService = TestBed.inject(FlowService);
        vi.spyOn(TestBed.inject(ToastService), 'warning').mockImplementation(() => undefined);
        const sourcePorts = () => flowService.connections().map((connection) => connection.sourcePortId);

        component.onConnectionAdded({
            fOutputId: blockedPort,
            fInputId: 'py1_python-in',
        } as unknown as FCreateConnectionEvent);
        expect(sourcePorts()).toEqual([]);

        component.onConnectionAdded({
            fOutputId: openPort,
            fInputId: 'py1_python-in',
        } as unknown as FCreateConnectionEvent);
        expect(sourcePorts()).toEqual([openPort]);

        component.onReassignConnection({
            connectionId: flowService.connections()[0].id,
            endpoint: 'source',
            nextSourceId: blockedPort,
        } as unknown as FReassignConnectionEvent);
        expect(sourcePorts()).toEqual([openPort]);

        // Moving the other end of a connection from an open route port is still allowed.
        component.onReassignConnection({
            connectionId: flowService.connections()[0].id,
            endpoint: 'target',
            nextTargetId: 'py2_python-in',
        } as unknown as FReassignConnectionEvent);
        expect(
            flowService.connections().map((connection) => [connection.sourcePortId, connection.targetPortId])
        ).toEqual([[openPort, 'py2_python-in']]);
    });

    // A flow saved before node sizes came from the frontend stores an outdated agent size. Opening it
    // routes the wires; a save must drop the stored size so reopening does not mark the flow as changed.
    it('drops an outdated stored node size on save, so the reopened flow has no unsaved changes', () => {
        const graph: GraphDto = {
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
                    id: 1,
                    graph: 1,
                    start_node_id: liveAgent.id,
                    end_node_id: liveTask.id,
                    // Hand-placed bends that met the agent's right port while it was stored 900x40.
                    metadata: {
                        waypoints: [
                            { x: 1100, y: 20 },
                            { x: 1100, y: 430 },
                        ],
                    },
                },
            ],
        };
        const open = (openedGraph: GraphDto): void => {
            const loadedFlow = buildFlowModelFromGraphDto(openedGraph);
            mount(false, loadedFlow, {
                beforeCreate: () => {
                    TestBed.inject(FlowService).setFlow(loadedFlow);
                    TestBed.inject(SavedFlowStateService).setSavedFlow(cloneFlowState(loadedFlow));
                },
            });
        };
        open(graph);
        const flowService = TestBed.inject(FlowService);
        const agent = flowService.nodes().find((node) => node.type === NodeType.AGENT)!;
        flowService.updateNode({ ...agent, node_name: 'Researcher' });

        // What the flow page sends on save.
        const previous = buildFlowModelFromGraphDto(graph);
        const flowToSave = clearStaleIds(previous, flowService.getFlowState());
        const idMap = buildUuidToBackendIdMap(flowToSave.nodes);
        const payload = buildBulkSavePayload(
            graph.id,
            getNodeDiff(previous, flowToSave),
            getConnectionDiff(previous, flowToSave, idMap),
            flowToSave,
            idMap,
            graph.save_version,
            previous
        );
        expect(payload['agent_node_list']).toEqual([
            expect.objectContaining({ id: liveAgent.id, metadata: { position: { x: 0, y: 0 } } }),
        ]);

        // The backend stores each row written with the metadata it was sent.
        const sentMetadata = (listKey: string) =>
            new Map(
                (payload[listKey] as { id?: number; metadata?: Record<string, unknown> }[]).map((row) => [
                    row.id,
                    row.metadata,
                ])
            );
        const sentAgents = sentMetadata('agent_node_list');
        const sentEdges = sentMetadata('edge_list');
        TestBed.resetTestingModule();
        open({
            ...graph,
            agent_node_list: graph.agent_node_list!.map((row) => ({
                ...row,
                metadata: sentAgents.get(row.id) ?? row.metadata,
            })),
            edge_list: graph.edge_list.map((row) => ({ ...row, metadata: sentEdges.get(row.id) ?? row.metadata })),
        });

        expect(TestBed.inject(SavedFlowStateService).hasUnsavedChanges()).toBe(false);
    });
});
