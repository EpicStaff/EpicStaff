import { Dialog as CdkDialog, DialogRef } from '@angular/cdk/dialog';
import { HttpContext, HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, forwardRef, inject, input, NO_ERRORS_SCHEMA, output, signal, WritableSignal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltipModule } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import {
    AppSvgIconComponent,
    ConfirmationDialogData,
    ConfirmationDialogService,
    ConfirmationResult,
    ConfirmationResultWithOptions,
    SpinnerComponent,
    UnsavedChangesDialogService,
} from '@shared/components';
import {
    ActionCode,
    BulkDeleteResponse,
    DEFAULT_USER_PREFERENCES,
    FlowEditorPreferences,
    GetMeResponse,
    GraphSessionStatus,
    NodeType,
    ResourceCode,
} from '@shared/models';
import { LlmConfigStorageService, SecretsStorageService } from '@shared/services';
import { SECRET_CODE_COPY_NEEDS_USE_MESSAGE } from '@shared/utils';
import { BehaviorSubject, Observable, of, Subject, throwError } from 'rxjs';

import { wasHandledByForbiddenInterceptor } from '../../../../core/interceptors/forbidden-interceptor-handled.util';
import { UnsavedChangesRegistry } from '../../../../core/services/unsaved-changes-registry.service';
import { AgentDefinitionsApiService } from '../../../../features/agent-definitions/services/agent-definitions-api.service';
import { FlowAssistantService } from '../../../../features/flow-assistant/flow-assistant.service';
import { FlowSessionsListComponent } from '../../../../features/flows/components/flow-sessions-dialog/flow-sessions-list.component';
import { VersionHistoryPanelComponent } from '../../../../features/flows/components/version-history-panel/version-history-panel.component';
import { GetGraphLightRequest, GraphDto, GraphVersionDto } from '../../../../features/flows/models/graph.model';
import { SnapshotWebhookTriggerNode } from '../../../../features/flows/models/graph-version-preview.model';
import { CreateGraphWarningsService } from '../../../../features/flows/services/create-graph-warnings.service';
import { FlowsApiService } from '../../../../features/flows/services/flows-api.service';
import { FlowsStorageService } from '../../../../features/flows/services/flows-storage.service';
import { GraphCollaborationWsService } from '../../../../features/flows/services/graph-collaboration.ws.service';
import { RunGraphService } from '../../../../features/flows/services/run-graph-session.service';
import { FlowMessagesPanelComponent } from '../../../../pages/running-graph/components/flow-messages-panel/flow-messages-panel.component';
import { GraphMessagesComponent } from '../../../../pages/running-graph/components/graph-messages/graph-messages.component';
import { RunSessionSSEService } from '../../../../pages/running-graph/services/graph-session-sse.service';
import { PermissionRequirement, PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf, ORGANIZATION_A, PROFILE_URL } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import {
    provideLoadedExecutionTimeoutLimits,
    TEST_EXECUTION_TIMEOUT_LIMITS,
} from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { errorEnvelope } from '../../../../shared/testing/error-envelope.testing';
import { NodePanelShellComponent } from '../../../../visual-programming/components/node-panels/node-panel-shell/node-panel-shell.component';
import { PythonNodePanelComponent } from '../../../../visual-programming/components/node-panels/python-node-panel/python-node-panel.component';
import { AgentNode, AgentNodeTaskUi } from '../../../../visual-programming/core/models/agent-node.model';
import {
    CdtExplanation,
    CdtExplanations,
} from '../../../../visual-programming/core/models/classification-decision-table.model';
import { GetClassificationDecisionTableNodeRequest } from '../../../../visual-programming/core/models/classification-decision-table-node.model';
import { FlowModel } from '../../../../visual-programming/core/models/flow.model';
import { FlowFilePermission } from '../../../../visual-programming/core/models/flow-files.model';
import { FlowStorageAccessSummary } from '../../../../visual-programming/core/models/flow-storage-access-summary.model';
import { FlowViewport } from '../../../../visual-programming/core/models/flow-viewport.model';
import {
    AgentNodeModel,
    ClassificationDecisionTableNodeModel,
    GraphNoteModel,
    NodeModel,
    PythonNodeModel,
    ScheduleTriggerNodeModel,
    TaskNodeModel,
    WebhookTriggerNodeModel,
} from '../../../../visual-programming/core/models/node.model';
import { SubGraphNode } from '../../../../visual-programming/core/models/subgraph-node.model';
import { GetWebhookTriggerNodeRequest } from '../../../../visual-programming/core/models/webhook-trigger';
import { FLOW_EDITOR_STATE_PROVIDERS } from '../../../../visual-programming/core/providers/flow-editor-state.providers';
import { FlowGraphComponent } from '../../../../visual-programming/flow-graph/flow-graph.component';
import { CdtExplanationStoreService } from '../../../../visual-programming/services/cdt-explanation-store.service';
import { CdtExplanationsApiService } from '../../../../visual-programming/services/cdt-explanations-api.service';
import { FlowService } from '../../../../visual-programming/services/flow.service';
import { FlowIssuesService } from '../../../../visual-programming/services/flow-issues.service';
import {
    FlowReadOnlyService,
    HIDDEN_REFERENCES_MESSAGE,
} from '../../../../visual-programming/services/flow-readonly.service';
import { FlowSettingsService } from '../../../../visual-programming/services/flow-settings.service';
import { FlowTestRunService } from '../../../../visual-programming/services/flow-test-run.service';
import { LEGACY_FLOW_SETTINGS_KEY } from '../../../../visual-programming/services/legacy-flow-settings-import.service';
import { NodeAuthorshipStore } from '../../../../visual-programming/services/node-authorship.store';
import { NodeSaveErrorsStore } from '../../../../visual-programming/services/node-save-errors.store';
import { ScheduleTriggerRuntimeService } from '../../../../visual-programming/services/schedule-trigger-runtime.service';
import { SidePanelService } from '../../../../visual-programming/services/side-panel.service';
import { UndoRedoService } from '../../../../visual-programming/services/undo-redo.service';
import { mapAgentNodeToModel } from '../../../../visual-programming/utils/load/nodes/agent-node.mapper';
import { mapClassificationDecisionTableNodeToModel } from '../../../../visual-programming/utils/load/nodes/classification-decision-table-node.mapper';
import { mapGraphNoteToModel } from '../../../../visual-programming/utils/load/nodes/graph-note.mapper';
import { mapWebhookTriggerNodeToModel } from '../../../../visual-programming/utils/load/nodes/webhook-trigger-node.mapper';
import {
    liveAgent,
    liveClassificationTable,
    liveGraph,
    liveHumanApproval,
    livePython,
    liveStart,
    liveTask,
} from '../../../../visual-programming/utils/testing/live-graph.fixture';
import { FlowVisualProgrammingComponent } from './flow-visual-programming.component';

/** Past the page's private 1.5 s explanation-save debounce. */
const NODE_AUTOSAVE_WAIT_MS = 2000;
const CAPTURED_VIEWPORT: FlowViewport = { position: { x: 120, y: -40 }, scale: 0.75 };
/** The id of the user `memberOf` signs in. */
const USER_ID = 7;
const VERSION_A: GraphVersionDto = { id: 11, graph_id: 1, name: 'Version A', description: '', created_at: '' };
/** The authorship the backend renders on a node nobody has edited since it was created. */
const UNEDITED_NODE = {
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

function graphDto(overrides: Partial<GraphDto> = {}): GraphDto {
    return {
        id: 1,
        uuid: 'graph-uuid',
        name: 'Flow',
        description: '',
        save_version: 1,
        // The server always sends the flow's rows, empty or not.
        storage_file_permissions: [],
        ...overrides,
    } as GraphDto;
}

const RESTORED_GRAPH = graphDto({
    save_version: 2,
    graph_note_list: [
        {
            id: 99,
            uuid: '00000000-0000-4000-8000-000000000099',
            created_at: '2026-01-01T00:00:00Z',
            node_name: 'Restored note',
            graph: 1,
            content: 'restored',
            metadata: {},
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
        },
    ],
});

@Component({
    selector: 'app-flow-graph',
    template: '',
    providers: [{ provide: FlowGraphComponent, useExisting: forwardRef(() => FlowGraphStubComponent) }],
})
class FlowGraphStubComponent {
    static instances: FlowGraphStubComponent[] = [];

    readonly flowState = input<FlowModel>();
    readonly currentFlowId = input<number>();
    readonly availableFlows = input<GetGraphLightRequest[]>([]);
    readonly flowName = input<string>();
    readonly initialNodeId = input<string | null>(null);
    readonly initialViewport = input<FlowViewport | null>(null);
    readonly isSaving = input(false);
    readonly hasUnsavedChanges = input(false);
    readonly save = output<FlowModel>();
    readonly openShortcuts = output<DOMRect>();
    readonly requestReload = output<void>();

    commitSidePanelToFlow = vi.fn((): boolean => true);
    captureViewport = vi.fn((): FlowViewport | null => CAPTURED_VIEWPORT);
    fitAfterNextFlowChange = vi.fn();
    restoreAfterNextFlowChange = vi.fn();
    emitSave = vi.fn();
    closeNodesSearch = vi.fn();
    openNodePanel = vi.fn();
    readonly isNodeMenuOpen = signal(false);

    constructor() {
        FlowGraphStubComponent.instances.push(this);
    }
}

/** Stands in for the real wrapper: its own editor services, filled with a "snapshot" flow. */
@Component({
    selector: 'app-flow-version-preview',
    template: '',
    providers: [...FLOW_EDITOR_STATE_PROVIDERS],
})
class FlowVersionPreviewStubComponent {
    readonly version = input.required<GraphVersionDto>();
    readonly flowsLight = input<unknown[]>([]);
    readonly liveFlow = input.required<FlowModel>();
    readonly closed = output<void>();
    readonly openShortcuts = output<DOMRect>();

    constructor() {
        inject(FlowService).setFlow({
            nodes: [{ id: 'snapshot-node', node_name: 'Snapshot node' } as FlowModel['nodes'][number]],
            connections: [],
            storageFilePermissions: [],
        });
    }
}

@Component({ selector: 'app-flow-header', template: '' })
class FlowHeaderStubComponent {
    readonly graphName = input<string>();
    readonly graphId = input<number>();
    readonly isAssistantOpen = input(false);
    readonly graph = input<GraphDto>();
    readonly isSaving = input(false);
    readonly isRunning = input(false);
    readonly isPreviewMode = input(false);
    readonly runStatus = input<unknown>(null);
    readonly saveStatus = input<unknown>(null);
    readonly editors = input<unknown[]>([]);
    readonly save = output<void>();
    readonly saveVersion = output<void>();
    readonly viewVersionHistory = output<void>();
    readonly viewSessions = output<void>();
    readonly run = output<void>();
    readonly getCurl = output<void>();
    readonly toggleAssistant = output<void>();
    readonly flowEdited = output<GraphDto>();
}

@Component({ selector: 'app-flow-assistant-panel', template: '' })
class FlowAssistantPanelStubComponent {}

@Component({ selector: 'app-shortcuts-modal', template: '' })
class ShortcutsModalStubComponent {
    readonly open = input(false);
    readonly pos = input<unknown>(null);
    readonly heading = input('');
    readonly icon = input<string | null>(null);
    readonly sections = input<unknown[]>([]);
    readonly flows = input<readonly GetGraphLightRequest[]>([]);
    readonly currentFlowId = input<number | null>(null);
    readonly closed = output<void>();
}

@Component({
    selector: 'app-version-history-panel',
    template: '',
    providers: [{ provide: VersionHistoryPanelComponent, useExisting: forwardRef(() => VersionHistoryStubComponent) }],
})
class VersionHistoryStubComponent {
    readonly graphId = input<number>();
    readonly graphSaveVersion = input<number | undefined>();
    readonly entityActionsAllowed = input<ActionCode[] | undefined>();
    readonly hasUnsavedChanges = input(false);
    readonly selectedVersionId = input<number | null>(null);
    readonly previewedVersionId = input<number | null>(null);
    readonly closed = output<void>();
    readonly restoreRequested = output<GraphVersionDto>();
    readonly previewRequested = output<GraphVersionDto>();
    readonly versionDeleted = output<GraphVersionDto>();
    readonly versionUpdated = output<GraphVersionDto>();
    loadVersions = vi.fn();
}

describe('FlowVisualProgrammingComponent', () => {
    // jsdom has no ResizeObserver; the tooltip that shows only for a cut-short name needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    let fixture: ComponentFixture<FlowVisualProgrammingComponent>;
    let component: FlowVisualProgrammingComponent;
    let flowService: FlowService;
    let flowsApi: Record<string, ReturnType<typeof vi.fn>>;
    let unsavedChangesDialog: {
        confirm: ReturnType<typeof vi.fn>;
        confirmUnsavedFlowChanges: ReturnType<typeof vi.fn>;
    };
    let toast: Record<string, ReturnType<typeof vi.fn>>;
    let paramMap$: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
    let queryParamMap$: BehaviorSubject<ReturnType<typeof convertToParamMap>>;
    /** A signal, so FlowReadOnlyService's computed re-reads it when a test revokes Flows:Update. */
    let canUpdateFlows: WritableSignal<boolean>;
    let connectionStatus: WritableSignal<string>;
    let runGraph: Record<string, ReturnType<typeof vi.fn>>;
    let runSessionSse: { stopStream: ReturnType<typeof vi.fn>; startStream: ReturnType<typeof vi.fn> };
    let isStreaming: ReturnType<typeof signal<boolean>>;
    let sessionStatus: ReturnType<typeof signal<GraphSessionStatus>>;
    // A signal, so FlowReadOnlyService's computed permissions follow a change made inside a test.
    let canRunFlows: WritableSignal<boolean>;
    let canUseSecrets: WritableSignal<boolean>;
    let explanationsApi: { saveExplanations: ReturnType<typeof vi.fn> };
    let flowsStorage: { bulkDelete: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        explanationsApi = { saveExplanations: vi.fn() };
        FlowGraphStubComponent.instances = [];
        canUpdateFlows = signal(true);
        connectionStatus = signal('connected');
        flowsApi = {
            getGraphById: vi.fn().mockReturnValue(of(graphDto())),
            getGraphsLight: vi.fn().mockReturnValue(of([])),
            bulkSaveGraph: vi.fn().mockReturnValue(of(graphDto({ save_version: 2 }))),
            restoreGraphVersion: vi.fn().mockReturnValue(of({ restored: true, graph_id: 1, warnings: [] })),
            saveGraphVersion: vi.fn(),
            patchGraph: vi.fn(),
            getSubflowUsage: vi.fn(),
            getRunRefusal: vi.fn().mockReturnValue(of(null)),
        };
        flowsStorage = {
            bulkDelete: vi.fn((ids: number[]) =>
                of<BulkDeleteResponse>({
                    dry_run: false,
                    deleted_count: ids.length,
                    deleted_ids: ids,
                    deletable_ids: [],
                    not_found_ids: [],
                    skipped: [],
                    usage: {},
                })
            ),
        };
        unsavedChangesDialog = { confirm: vi.fn(), confirmUnsavedFlowChanges: vi.fn() };
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() };
        runGraph = { runGraph: vi.fn(), runTestSession: vi.fn() };
        runSessionSse = { stopStream: vi.fn(), startStream: vi.fn() };
        isStreaming = signal(false);
        sessionStatus = signal(GraphSessionStatus.RUNNING);
        canRunFlows = signal(true);
        canUseSecrets = signal(true);
        const paramMap = convertToParamMap({ id: '1' });
        paramMap$ = new BehaviorSubject(paramMap);
        const queryParamMap = convertToParamMap({});
        queryParamMap$ = new BehaviorSubject(queryParamMap);

        TestBed.configureTestingModule({
            imports: [FlowVisualProgrammingComponent],
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                // The sessions panel is the real one; it loads the sessions and stops one over HTTP.
                provideHttpClient(),
                provideHttpClientTesting(),
                {
                    provide: ActivatedRoute,
                    useValue: {
                        paramMap: paramMap$,
                        queryParamMap: queryParamMap$,
                        snapshot: { paramMap, queryParamMap },
                    },
                },
                { provide: Router, useValue: { navigate: vi.fn() } },
                { provide: FlowsApiService, useValue: flowsApi },
                { provide: FlowsStorageService, useValue: flowsStorage },
                { provide: ToastService, useValue: toast },
                { provide: RunGraphService, useValue: runGraph },
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: UnsavedChangesDialogService, useValue: unsavedChangesDialog },
                { provide: CreateGraphWarningsService, useValue: { readPending: () => [] } },
                {
                    provide: RunSessionSSEService,
                    useValue: { ...runSessionSse, isStreaming, status: sessionStatus },
                },
                {
                    provide: PermissionsService,
                    useValue: {
                        // Use follows its own signal per resource; the other actions follow the update signal.
                        can: (resource: ResourceCode, action: ActionCode) => {
                            if (action !== ActionCode.Use) return canUpdateFlows();
                            return resource === ResourceCode.Secrets ? canUseSecrets() : canRunFlows();
                        },
                        canAny: (_resource: ResourceCode, actions: ActionCode[]) =>
                            actions.some((action) => (action === ActionCode.Use ? canRunFlows() : canUpdateFlows())),
                        meets: (requirement: PermissionRequirement) =>
                            requirement.anyOf.some((action) =>
                                action === ActionCode.Use ? canRunFlows() : canUpdateFlows()
                            ),
                        canEditSecrets: () => false,
                        // The real ProfileService reports the signed-in user's superadmin flag here.
                        setSuperadmin: () => undefined,
                    },
                },
                { provide: LlmConfigStorageService, useValue: { getAllConfigs: () => of([]) } },
                {
                    provide: AgentDefinitionsApiService,
                    useValue: { refreshDefinitions: () => of([]), getAgentDefinitions: () => of([]) },
                },
                { provide: UnsavedChangesRegistry, useValue: { register: vi.fn(), unregister: vi.fn() } },
                {
                    provide: GraphCollaborationWsService,
                    useValue: {
                        editors: signal([]),
                        connectionStatus,
                        graphSaved$: new Subject(),
                        connect: vi.fn(),
                        disconnect: vi.fn(),
                    },
                },
                { provide: FlowAssistantService, useValue: { isOpen: signal(false), toggle: vi.fn() } },
                { provide: CdtExplanationsApiService, useValue: explanationsApi },
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
        TestBed.overrideComponent(NodePanelShellComponent, { add: { providers: [NodeAuthorshipStore] } });
        // The message stream of a session is not what these tests look at.
        TestBed.overrideComponent(FlowMessagesPanelComponent, {
            remove: { imports: [GraphMessagesComponent] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(FlowVisualProgrammingComponent, {
            set: {
                imports: [
                    AppSvgIconComponent,
                    SpinnerComponent,
                    MatTooltipModule,
                    FlowHeaderStubComponent,
                    FlowGraphStubComponent,
                    FlowVersionPreviewStubComponent,
                    ShortcutsModalStubComponent,
                    VersionHistoryStubComponent,
                    FlowAssistantPanelStubComponent,
                    FlowMessagesPanelComponent,
                ],
            },
        });

        fixture = TestBed.createComponent(FlowVisualProgrammingComponent);
        component = fixture.componentInstance;
        flowService = TestBed.inject(FlowService);
        fixture.detectChanges();
    });

    function liveCanvas(): FlowGraphStubComponent | undefined {
        const element = fixture.nativeElement.querySelector('app-flow-graph');
        return element ? FlowGraphStubComponent.instances.at(-1) : undefined;
    }

    function makeLiveFlowDirty(): void {
        const flow = flowService.getFlowState();
        flowService.setFlow({
            ...flow,
            nodes: flow.nodes.map((node) => ({ ...node, position: { x: 4242, y: 0 } })),
        });
    }

    function pressCtrlS(target: EventTarget = window): KeyboardEvent {
        const event = new KeyboardEvent('keydown', {
            code: 'KeyS',
            key: 's',
            ctrlKey: true,
            bubbles: true,
            cancelable: true,
        });
        target.dispatchEvent(event);
        return event;
    }

    function flowSaveRequestsAcrossAllCanvases(): number {
        return FlowGraphStubComponent.instances.reduce((count, canvas) => count + canvas.emitSave.mock.calls.length, 0);
    }

    /** Signs `user` in the way the app does: the profile request is answered with them. */
    function signInAs(user: GetMeResponse): void {
        TestBed.inject(ProfileService).getCurrentUser().subscribe();
        TestBed.inject(HttpTestingController).expectOne({ method: 'GET', url: PROFILE_URL }).flush(user);
    }

    function header(): FlowHeaderStubComponent {
        fixture.detectChanges();
        return fixture.debugElement.query(By.directive(FlowHeaderStubComponent))
            .componentInstance as FlowHeaderStubComponent;
    }

    describe('the view of the flow for the signed-in user', () => {
        const LEFT_VIEWPORT: FlowViewport = { position: { x: -500, y: 260 }, scale: 0.3 };

        function signIn(flowEditor: Partial<FlowEditorPreferences>): void {
            const user = memberOf(ORGANIZATION_A);
            signInAs({
                ...user,
                preferences: { ...user.preferences, flow_editor: { ...user.preferences.flow_editor, ...flowEditor } },
            });
        }

        function openFlow(graphId: number): void {
            flowsApi['getGraphById'].mockReturnValue(of(graphDto({ id: graphId })));
            paramMap$.next(convertToParamMap({ id: String(graphId) }));
            fixture.detectChanges();
        }

        beforeEach(() => localStorage.clear());

        it('restores the saved viewport when on_open is restore', () => {
            signIn({ on_open: 'restore' });
            localStorage.setItem(`flow-viewport:${USER_ID}:2`, JSON.stringify(LEFT_VIEWPORT));
            const canvas = liveCanvas()!;

            openFlow(2);

            expect(canvas.restoreAfterNextFlowChange).toHaveBeenCalledWith(LEFT_VIEWPORT);
            expect(canvas.fitAfterNextFlowChange).not.toHaveBeenCalled();
            expect(liveCanvas()!.initialViewport()).toEqual(LEFT_VIEWPORT);
        });

        it('fits the flow when on_open is fit, even where the user left it before', () => {
            signIn({ on_open: 'fit' });
            localStorage.setItem(`flow-viewport:${USER_ID}:2`, JSON.stringify(LEFT_VIEWPORT));
            const canvas = liveCanvas()!;

            openFlow(2);

            expect(canvas.fitAfterNextFlowChange).toHaveBeenCalled();
            expect(canvas.restoreAfterNextFlowChange).not.toHaveBeenCalled();
            expect(liveCanvas()!.initialViewport()).toBeNull();
        });

        it.each([
            ['opening another flow', () => openFlow(2)],
            ['leaving the page', () => fixture.destroy()],
        ])('remembers where the user left the flow when %s', (_case, leave) => {
            signIn({});

            leave();

            expect(JSON.parse(localStorage.getItem(`flow-viewport:${USER_ID}:1`)!)).toEqual(CAPTURED_VIEWPORT);
        });

        it('clears the override when the flow is left', () => {
            const settings = TestBed.inject(FlowSettingsService);
            TestBed.inject(HttpTestingController)
                .expectOne({ method: 'GET', url: '/api/graphs/1/my-view-settings/' })
                .flush({ settings: { show_minimap: false } });
            expect(settings.showMinimap()).toBe(false);

            fixture.destroy();

            expect(settings.showMinimap()).toBe(true);
        });
    });

    describe('flow settings an older version kept in this browser', () => {
        beforeEach(() => localStorage.clear());
        afterEach(() => localStorage.clear());

        it('are moved to the account once when the flow editor opens', () => {
            localStorage.setItem(LEGACY_FLOW_SETTINGS_KEY, JSON.stringify({ arrowColors: false }));
            const http = TestBed.inject(HttpTestingController);

            signInAs(memberOf(ORGANIZATION_A));
            TestBed.tick();
            paramMap$.next(convertToParamMap({ id: '2' }));
            fixture.detectChanges();

            const move = http.expectOne({ method: 'PATCH', url: '/api/profile/preferences/flow_editor/' });
            expect(move.request.body).toEqual({ arrow_colors: false });
            move.flush({ ...DEFAULT_USER_PREFERENCES.flow_editor, arrow_colors: false });
            expect(localStorage.getItem(LEGACY_FLOW_SETTINGS_KEY)).toBeNull();
            http.expectNone({ method: 'PATCH', url: '/api/profile/preferences/flow_editor/' });
        });
    });

    describe('version preview', () => {
        function enterPreview(): void {
            component.onVersionPreviewRequested(VERSION_A);
            fixture.detectChanges();
        }

        it('saves only the live flow, never the previewed version, when leaving the page while previewing', () => {
            makeLiveFlowDirty();
            enterPreview();
            unsavedChangesDialog.confirmUnsavedFlowChanges.mockImplementation((onSave: () => Observable<boolean>) => {
                onSave().subscribe();
                return of('save');
            });

            (component.canDeactivate() as Observable<boolean>).subscribe();

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            const payload = JSON.stringify(flowsApi['bulkSaveGraph'].mock.calls[0][1]);
            expect(payload).toContain('"x":4242');
            expect(payload).not.toContain('snapshot-node');
        });

        it('refuses to restore a version with trigger nodes for a user without Use on flows, saving nothing', () => {
            const webhookSnapshot: SnapshotWebhookTriggerNode = {
                id: 21,
                node_type: 'WebhookTriggerNode',
                node_name: 'Orders hook',
                metadata: {},
                node_number: null,
                webhook_trigger: null,
                input_map: {},
                output_variable_path: null,
                python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '' },
            };
            flowsApi['previewGraphVersion'] = vi
                .fn()
                .mockReturnValue(of({ snapshot: { nodes: [webhookSnapshot] }, warnings: [], node_authorship: {} }));
            const refusal = vi
                .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
                .mockReturnValue(of<ConfirmationResult>('close'));
            unsavedChangesDialog.confirm.mockReturnValue(of('save'));
            canRunFlows.set(false);
            enterPreview();
            makeLiveFlowDirty();

            // As the user does it: opens the version history from the header and picks Restore.
            const header = fixture.debugElement.query(By.directive(FlowHeaderStubComponent))
                .componentInstance as FlowHeaderStubComponent;
            header.viewVersionHistory.emit();
            fixture.detectChanges();
            const history = fixture.debugElement.query(By.directive(VersionHistoryStubComponent))
                .componentInstance as VersionHistoryStubComponent;
            history.restoreRequested.emit(VERSION_A);
            fixture.detectChanges();

            expect(refusal).toHaveBeenCalledOnce();
            expect(unsavedChangesDialog.confirm).not.toHaveBeenCalled();
            expect(fixture.nativeElement.querySelector('app-flow-version-preview')).not.toBeNull();
            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
            expect(flowsApi['restoreGraphVersion']).not.toHaveBeenCalled();
        });

        it.each(['save', 'dont-save'] as const)(
            'restoring from the preview via "%s" sends the backup choice and shows the restored graph',
            (dialogResult) => {
                const restoredGraph$ = new Subject<GraphDto>();
                enterPreview();
                flowsApi['getGraphById'].mockReturnValue(restoredGraph$);
                unsavedChangesDialog.confirm.mockReturnValue(of(dialogResult));

                component.onVersionRestoreRequested(VERSION_A);
                fixture.detectChanges();

                expect(flowsApi['restoreGraphVersion']).toHaveBeenCalledWith(VERSION_A.id, dialogResult === 'save', 1);

                restoredGraph$.next(RESTORED_GRAPH);
                restoredGraph$.complete();
                fixture.detectChanges();

                expect(component.previewedVersion()).toBeNull();
                expect(
                    liveCanvas()!
                        .flowState()!
                        .nodes.some((node) => node.backendId === 99)
                ).toBe(true);
            }
        );

        it('restores nothing and keeps the preview when the restore dialog is cancelled', () => {
            const dialogResult$ = new Subject<string>();
            enterPreview();
            unsavedChangesDialog.confirm.mockReturnValue(dialogResult$);

            component.onVersionRestoreRequested(VERSION_A);
            fixture.detectChanges();
            dialogResult$.next('cancel');
            dialogResult$.complete();
            fixture.detectChanges();

            expect(component.previewedVersion()).toEqual(VERSION_A);
            expect(fixture.nativeElement.querySelector('app-flow-version-preview')).not.toBeNull();
            expect(flowsApi['restoreGraphVersion']).not.toHaveBeenCalled();
        });

        it('does not enter the preview when the open node panel cannot be committed', () => {
            liveCanvas()!.commitSidePanelToFlow.mockReturnValue(false);

            enterPreview();

            expect(component.previewedVersion()).toBeNull();
            expect(fixture.nativeElement.querySelector('app-flow-version-preview')).toBeNull();
            expect(liveCanvas()).toBeDefined();
        });

        describe('restore permission checks', () => {
            const WEBHOOK_SNAPSHOT: SnapshotWebhookTriggerNode = {
                id: 21,
                node_type: 'WebhookTriggerNode',
                node_name: 'Orders hook',
                metadata: {},
                node_number: null,
                webhook_trigger: null,
                input_map: {},
                output_variable_path: null,
                python_code: { code: 'def main(): pass', entrypoint: 'main', libraries: '' },
            };
            let previewGraphVersion: ReturnType<typeof vi.fn>;
            let refusal: ReturnType<typeof vi.spyOn>;

            beforeEach(() => {
                previewGraphVersion = vi.fn();
                flowsApi['previewGraphVersion'] = previewGraphVersion;
                refusal = vi
                    .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
                    .mockReturnValue(of<ConfirmationResult>('close'));
                unsavedChangesDialog.confirm.mockReturnValue(of('dont-save'));
                flowsApi['getGraphById'].mockReturnValue(of(RESTORED_GRAPH));
            });

            /** As the user does it: opens the version history from the header and picks Restore. */
            function requestRestore(): void {
                header().viewVersionHistory.emit();
                fixture.detectChanges();
                const history = fixture.debugElement.query(By.directive(VersionHistoryStubComponent))
                    .componentInstance as VersionHistoryStubComponent;
                history.restoreRequested.emit(VERSION_A);
                fixture.detectChanges();
            }

            /** The version's webhook code declares the secret API_TOKEN, as the backend records it: by name. */
            const SECRET_CODE_SNAPSHOT = {
                nodes: [WEBHOOK_SNAPSHOT],
                secret_declarations: { nodes: { '21': { python_code: ['API_TOKEN'] } } },
            };

            it('refuses code that reads secrets without Secrets:Use before the backup question', () => {
                canUseSecrets.set(false);
                previewGraphVersion.mockReturnValue(
                    of({ snapshot: SECRET_CODE_SNAPSHOT, warnings: [], node_authorship: {} })
                );
                enterPreview();
                makeLiveFlowDirty();

                requestRestore();

                expect(refusal).toHaveBeenCalledOnce();
                expect(unsavedChangesDialog.confirm).not.toHaveBeenCalled();
                expect(flowsApi['restoreGraphVersion']).not.toHaveBeenCalled();
            });

            it.each([
                ['code that reads secrets, for a user with Secrets:Use', true, SECRET_CODE_SNAPSHOT],
                ['no trigger nodes, for a user without Use on flows', false, { nodes: [] }],
                ['trigger nodes, for a user with Use on flows', true, { nodes: [WEBHOOK_SNAPSHOT] }],
            ])('restores a version with %s', (_case, canRun, snapshot) => {
                canRunFlows.set(canRun);
                previewGraphVersion.mockReturnValue(of({ snapshot, warnings: [], node_authorship: {} }));
                enterPreview();

                requestRestore();

                expect(refusal).not.toHaveBeenCalled();
                expect(flowsApi['restoreGraphVersion']).toHaveBeenCalledWith(VERSION_A.id, false, 1);
            });
        });
    });

    describe('Ctrl+S', () => {
        const pythonNode = {
            id: 'python-1',
            backendId: livePython.id,
            type: NodeType.PYTHON,
            node_name: 'Python-Node (#1)',
            python_code_id: 12,
            data: { code: 'def main(): pass', entrypoint: 'main', libraries: [], secret_ids: [], secret_names: [] },
            test_input: {},
            position: { x: 0, y: 0 },
            ports: null,
            size: { width: 200, height: 100 },
            input_map: {},
            output_variable_path: null,
        } as unknown as NodeModel;

        it('saves the flow', () => {
            const event = pressCtrlS();

            expect(event.defaultPrevented).toBe(true);
            expect(flowSaveRequestsAcrossAllCanvases()).toBe(1);
        });

        it('saves nothing in a read-only flow', () => {
            canUpdateFlows.set(false);

            pressCtrlS();

            expect(flowSaveRequestsAcrossAllCanvases()).toBe(0);
        });

        it('saves both the open node panel and the flow', async () => {
            flowService.setFlow({ nodes: [pythonNode], connections: [], storageFilePermissions: [] });
            TestBed.inject(SidePanelService).setSelectedNodeId(pythonNode.id);
            const panelFixture = TestBed.createComponent(NodePanelShellComponent);
            panelFixture.componentRef.setInput('node', pythonNode);
            panelFixture.detectChanges();
            await new Promise((resolve) => setTimeout(resolve, 0));
            panelFixture.detectChanges();
            const panelSaves: NodeModel[] = [];
            panelFixture.componentInstance.save.subscribe((node) => panelSaves.push(node));

            pressCtrlS();

            expect(panelSaves.map((node) => node.id)).toEqual([pythonNode.id]);
            expect(flowSaveRequestsAcrossAllCanvases()).toBe(1);
        });
    });

    describe('header button shortcuts', () => {
        const START_VARIABLES = { topic: 'pricing' };
        const CTRL_ENTER: KeyboardEventInit = { code: 'Enter', key: 'Enter', ctrlKey: true };
        const ALT_S: KeyboardEventInit = { code: 'KeyS', key: 's', altKey: true };
        const ALT_C: KeyboardEventInit = { code: 'KeyC', key: 'c', altKey: true };
        const ALT_K: KeyboardEventInit = { code: 'KeyK', key: 'k', altKey: true };
        let openDialog: ReturnType<typeof vi.spyOn>;
        let refusal: ReturnType<typeof vi.spyOn>;
        let copyToClipboard: ReturnType<typeof vi.fn>;
        let isAssistantOpen: WritableSignal<boolean>;

        beforeEach(() => {
            const startNodeList = [{ ...liveStart, variables: START_VARIABLES }];
            flowsApi['getGraphById'].mockReturnValue(of(graphDto({ start_node_list: startNodeList })));
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(graphDto({ save_version: 2, start_node_list: startNodeList }))
            );
            component.refreshCurrentFlow();
            fixture.detectChanges();
            runGraph['runGraph'].mockReturnValue(of({ session_id: 7 }));
            openDialog = vi
                .spyOn(TestBed.inject(CdkDialog), 'open')
                .mockReturnValue({ closed: of(undefined) } as unknown as DialogRef<unknown, unknown>);
            refusal = vi
                .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
                .mockReturnValue(of<ConfirmationResult>('close'));
            copyToClipboard = vi.fn().mockResolvedValue(undefined);
            Object.defineProperty(navigator, 'clipboard', {
                value: { writeText: copyToClipboard },
                configurable: true,
            });
            // Toggles like the real service, so a test sees the chat open.
            const assistant = TestBed.inject(FlowAssistantService) as unknown as {
                isOpen: WritableSignal<boolean>;
                toggle: ReturnType<typeof vi.fn>;
            };
            isAssistantOpen = assistant.isOpen;
            assistant.toggle.mockImplementation(() => isAssistantOpen.update((open) => !open));
        });

        afterEach(() => {
            Reflect.deleteProperty(navigator, 'clipboard');
        });

        function press(init: KeyboardEventInit): KeyboardEvent {
            const event = new KeyboardEvent('keydown', { ...init, bubbles: true, cancelable: true });
            window.dispatchEvent(event);
            return event;
        }

        it('Ctrl+Enter runs the flow with its start variables and streams the run', () => {
            press(CTRL_ENTER);

            expect(runGraph['runGraph']).toHaveBeenCalledExactlyOnceWith(1, START_VARIABLES);
            expect(runSessionSse.startStream).toHaveBeenCalledWith('7');
        });

        it('Ctrl+Enter saves unsaved changes before the run starts', () => {
            makeLiveFlowDirty();

            press(CTRL_ENTER);

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(runGraph['runGraph']).toHaveBeenCalledTimes(1);
        });

        it.each([
            ['Ctrl+Enter', CTRL_ENTER],
            ['Alt+K', ALT_K],
        ])('%s is refused and does nothing for a user who cannot run flows', (_key, init) => {
            canRunFlows.set(false);

            press(init);

            expect(refusal).toHaveBeenCalledOnce();
            expect(runGraph['runGraph']).not.toHaveBeenCalled();
            expect(copyToClipboard).not.toHaveBeenCalled();
        });

        it('Alt+S and Alt+C need no Run permission, like their buttons', () => {
            canRunFlows.set(false);

            press(ALT_S);
            press(ALT_C);

            expect(openDialog).toHaveBeenCalledWith(
                FlowSessionsListComponent,
                expect.objectContaining({ data: { flow: expect.objectContaining({ id: 1 }) } })
            );
            expect(isAssistantOpen()).toBe(true);
            expect(refusal).not.toHaveBeenCalled();
        });

        it('Ctrl+Enter starts no second run while the first one is starting', () => {
            runGraph['runGraph'].mockReturnValue(new Subject());

            press(CTRL_ENTER);
            press(CTRL_ENTER);

            expect(runGraph['runGraph']).toHaveBeenCalledTimes(1);
        });

        it.each([
            {
                refusal: 'a reached spend limit',
                status: 429,
                code: 'spend_limit_reached',
                detail: 'Daily spend limit of $100.00 reached. Resets 2026-12-09 00:00 UTC.',
                shownInFull: true,
            },
            {
                refusal: 'a rate limit that is not a spend limit',
                status: 429,
                code: 'throttled',
                detail: 'Request was throttled. Expected available in 30 seconds.',
                shownInFull: false,
            },
            {
                refusal: 'any other refusal',
                status: 400,
                code: 'invalid',
                detail: 'The flow has no start node.',
                shownInFull: false,
            },
        ])(
            'shows the server reason for $refusal of a run, in full: $shownInFull',
            ({ status, code, detail, shownInFull }) => {
                runGraph['runGraph'].mockReturnValue(
                    throwError(
                        () =>
                            new HttpErrorResponse({
                                status,
                                error: { type: 'client_error', errors: [{ code, detail, attr: null }] },
                            })
                    )
                );

                press(CTRL_ENTER);

                expect(toast['error']).toHaveBeenCalledOnce();
                const [message, , , options] = toast['error'].mock.calls[0];
                expect(message).toContain(detail);
                expect(options?.fullText ?? false).toBe(shownInFull);
            }
        );

        it('lists a refused run in the issues panel that the toast button opens', () => {
            const flowIssues = TestBed.inject(FlowIssuesService);
            runGraph['runGraph'].mockReturnValue(
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 400,
                            error: {
                                type: 'client_error',
                                errors: [{ code: 'invalid', detail: 'The flow has no start node.', attr: null }],
                            },
                        })
                )
            );

            press(CTRL_ENTER);
            toast['error'].mock.calls[0][3].action.run();

            expect(flowIssues.runRefusal()).toBe('The flow has no start node.');
            expect(flowIssues.isPanelOpen()).toBe(true);
        });
    });

    describe('Stop session key', () => {
        const CTRL_SHIFT_ENTER: KeyboardEventInit = { code: 'Enter', key: 'Enter', ctrlKey: true, shiftKey: true };
        const STOP_URL = '/api/sessions/7/stop/';
        let httpMock: HttpTestingController;
        let refusal: ReturnType<typeof vi.spyOn>;

        beforeEach(() => {
            httpMock = TestBed.inject(HttpTestingController);
            refusal = vi
                .spyOn(TestBed.inject(ConfirmationDialogService), 'confirm')
                .mockReturnValue(of<ConfirmationResult>('close'));
        });

        function pressStop(): void {
            window.dispatchEvent(
                new KeyboardEvent('keydown', { ...CTRL_SHIFT_ENTER, bubbles: true, cancelable: true })
            );
        }

        /** Opens the sessions panel as its toggle does; it selects the newest session, id 7. */
        function openSessionsPanel(status: GraphSessionStatus): void {
            fixture.nativeElement.querySelector('.collapse-toggle').click();
            fixture.detectChanges();
            httpMock
                .expectOne((request) => request.method === 'GET' && request.url === '/api/sessions/')
                .flush({
                    count: 1,
                    next: null,
                    previous: null,
                    results: [
                        {
                            id: 7,
                            graph_id: 1,
                            graph_name: 'Flow',
                            status,
                            status_updated_at: '2026-01-01T00:00:00Z',
                            created_at: '2026-01-07T00:00:00Z',
                            finished_at: null,
                            trigger: null,
                        },
                    ],
                });
            fixture.detectChanges();
        }

        it.each([GraphSessionStatus.RUNNING, GraphSessionStatus.WAITING_FOR_USER])(
            'Ctrl+Shift+Enter stops the selected %s session',
            (status) => {
                openSessionsPanel(status);

                pressStop();

                httpMock.expectOne({ method: 'POST', url: STOP_URL });
                expect(refusal).not.toHaveBeenCalled();
            }
        );

        it('Ctrl+Shift+Enter is refused and stops nothing for a user who cannot run flows', () => {
            canRunFlows.set(false);
            openSessionsPanel(GraphSessionStatus.RUNNING);

            pressStop();

            expect(refusal).toHaveBeenCalledOnce();
            httpMock.expectNone({ method: 'POST' });
        });
    });

    describe('test run from a trigger node', () => {
        const savedWebhook: GetWebhookTriggerNodeRequest = {
            id: 21,
            uuid: '00000000-0000-4000-8000-000000000021',
            graph: 1,
            node_number: 1,
            node_name: 'Webhook Trigger #1',
            python_code: { id: 5, code: 'def main(trigger_payload): pass', entrypoint: 'main' },
            input_map: {},
            output_variable_path: null,
            webhook_trigger_path: '',
            metadata: {},
            webhook_trigger: null,
            test_payload: {},
            created_at: '2026-01-01T00:00:00Z',
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
        };
        let testRun: FlowTestRunService;
        let webhookNode: WebhookTriggerNodeModel;

        beforeEach(() => {
            testRun = TestBed.inject(FlowTestRunService);
            // Added since the last save: its backend id only exists once the run has saved the flow.
            webhookNode = { ...mapWebhookTriggerNodeToModel(savedWebhook), backendId: null };
            flowService.setFlow({ ...flowService.getFlowState(), nodes: [webhookNode] });
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(graphDto({ save_version: 2, webhook_trigger_node_list: [savedWebhook] }))
            );
        });

        it('starts no flow run while the test run starts', () => {
            const response$ = new Subject<{ session_id: number }>();
            runGraph['runTestSession'].mockReturnValue(response$);

            testRun.request('webhook-trigger', webhookNode.id, {});
            component.handleRunFlow();

            expect(runGraph['runGraph']).not.toHaveBeenCalled();

            response$.next({ session_id: 8 });
            response$.complete();
            expect(component.isRunning()).toBe(false);
        });

        it.each([
            [
                'one line per payload problem',
                [
                    {
                        code: 'test_run_payload_invalid',
                        detail: "'edited_message': not a field parent selected",
                        attr: 'payload',
                        context: null,
                    },
                ],
                ["'edited_message': not a field parent selected"],
            ],
            [
                'one line naming the field for another refusal',
                [{ code: 'invalid', detail: 'Test payload must be a JSON object.', attr: 'payload', context: null }],
                ['payload: Test payload must be a JSON object.'],
            ],
        ])('holds a 400 payload refusal against the node, as %s', (_case, errors, expectedErrors) => {
            runGraph['runTestSession'].mockReturnValue(
                throwError(() => new HttpErrorResponse({ status: 400, error: { type: 'client_error', errors } }))
            );

            testRun.request('webhook-trigger', webhookNode.id, { edited_message: {} });

            expect(testRun.serverErrors().get(webhookNode.id)).toEqual(expectedErrors);
        });

        it('starts no run when the save fails', () => {
            flowsApi['bulkSaveGraph'].mockReturnValue(
                throwError(
                    () =>
                        new HttpErrorResponse({
                            status: 500,
                            error: { type: 'server_error', errors: [{ code: 'unknown', detail: 'Boom' }] },
                        })
                )
            );

            testRun.request('webhook-trigger', webhookNode.id, {});

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(runGraph['runTestSession']).not.toHaveBeenCalled();
            expect(component.isRunning()).toBe(false);
        });

        it('starts neither run while the flow is being saved', () => {
            flowsApi['bulkSaveGraph'].mockReturnValue(new Subject<GraphDto>());
            component.onGraphSave(flowService.getFlowState());

            testRun.request('webhook-trigger', webhookNode.id, {});
            component.handleRunFlow();

            expect(runGraph['runTestSession']).not.toHaveBeenCalled();
            expect(runGraph['runGraph']).not.toHaveBeenCalled();
            expect(component.isRunning()).toBe(false);
        });

        it('does not start a run for a node removed before the save finished', () => {
            testRun.request('webhook-trigger', 'removed-node', {});

            expect(runGraph['runTestSession']).not.toHaveBeenCalled();
        });
    });

    describe('when another user saves the flow', () => {
        const REMOTE_GRAPH = graphDto({
            save_version: 2,
            graph_note_list: [
                {
                    id: 77,
                    uuid: '00000000-0000-4000-8000-000000000077',
                    created_at: '2026-01-01T00:00:00Z',
                    node_name: 'Remote note',
                    graph: 1,
                    content: 'remote',
                    metadata: {},
                    created_by: null,
                    last_edited_by: null,
                    last_edited_at: null,
                },
            ],
        });

        beforeEach(() => {
            flowsApi['getGraphById'].mockClear();
            flowsApi['getGraphById'].mockReturnValue(of(REMOTE_GRAPH));
        });

        function remoteSave(
            savedBy: { user_id: number | null; display_name: string } = {
                user_id: 7,
                display_name: 'Another user',
            }
        ): void {
            TestBed.inject(GraphCollaborationWsService).graphSaved$.next({
                type: 'graph_saved',
                graph_id: 1,
                new_save_version: 2,
                saved_by: savedBy,
                saved_at: '',
            });
            fixture.detectChanges();
        }

        function showsRemoteSave(): boolean {
            return flowService.getFlowState().nodes.some((node) => node.backendId === 77);
        }

        it('reads the lists of visible items again with the reload: a flow made since the open is no longer hidden', () => {
            // The node names its subflow, as every loaded node does; flow 40 was made after the editor opened.
            const withNewSubflow = (saveVersion: number): GraphDto =>
                graphDto({
                    save_version: saveVersion,
                    subgraph_node_list: [
                        {
                            ...liveGraph.subgraph_node_list![0],
                            subgraph: 40,
                            reference_names: { subgraph: 'New flow' },
                        },
                    ],
                });
            const subflowNode = (): NodeModel => flowService.nodes().find((node) => node.type === NodeType.SUBGRAPH)!;
            const readOnly = TestBed.inject(FlowReadOnlyService);
            flowsApi['getGraphById'].mockReturnValue(of(withNewSubflow(1)));
            component.refreshCurrentFlow();
            fixture.detectChanges();
            expect(readOnly.holdsHiddenReference(subflowNode())).toBe(true);

            flowsApi['getGraphsLight'].mockReturnValue(of([{ id: 40, name: 'New flow' }]));
            flowsApi['getGraphById'].mockReturnValue(of(withNewSubflow(2)));
            remoteSave();

            expect(readOnly.holdsHiddenReference(subflowNode())).toBe(false);
        });

        it('loads a save by a plugin, never taking it for the signed-in person', () => {
            // No profile is loaded here (the current user id is undefined), the case a loose `==` would take for "me".
            remoteSave({ user_id: null, display_name: 'Weather (plugin)' });

            expect(showsRemoteSave()).toBe(true);
        });

        it('loads the save into a clean editor and drops the undo history from before it', () => {
            const undoRedo = TestBed.inject(UndoRedoService);
            undoRedo.setUndoStack([flowService.getFlowState()]);

            remoteSave();

            expect(showsRemoteSave()).toBe(true);
            expect(component.versionHistoryGraphSaveVersion()).toBe(2);
            expect(component.hasUnsavedChangesSignal()).toBe(false);
            expect(undoRedo.canUndo()).toBe(false);
        });

        it.each([
            [
                'the open node panel closes, since its edits are not in the flow yet',
                () => TestBed.inject(SidePanelService).setSelectedNodeId('open-node'),
                () => TestBed.inject(SidePanelService).clearSelection(),
            ],
            [
                'the version preview closes',
                () => component.onVersionPreviewRequested(VERSION_A),
                () => component.onPreviewExit(),
            ],
        ])('waits until %s', (_case, open, close) => {
            open();
            fixture.detectChanges();

            remoteSave();
            expect(flowsApi['getGraphById']).not.toHaveBeenCalled();

            close();
            fixture.detectChanges();
            expect(showsRemoteSave()).toBe(true);
        });

        it('discards the loaded save when the flow was edited while it loaded', () => {
            const remoteGraph$ = new Subject<GraphDto>();
            flowsApi['getGraphById'].mockReturnValue(remoteGraph$);
            remoteSave();

            makeLiveFlowDirty();
            remoteGraph$.next(REMOTE_GRAPH);
            remoteGraph$.complete();
            fixture.detectChanges();

            expect(showsRemoteSave()).toBe(false);
            expect(component.hasUnsavedChangesSignal()).toBe(true);
            expect(component.versionHistoryGraphSaveVersion()).toBe(1);
        });

        it.each([
            ['the request fails', () => throwError(() => new HttpErrorResponse({ status: 500 }))],
            ['the backend returns a graph older than the save', () => of(graphDto())],
        ])('keeps the old save_version when %s', (_case, response) => {
            flowsApi['getGraphById'].mockReturnValue(response());

            remoteSave();

            expect(component.versionHistoryGraphSaveVersion()).toBe(1);
        });
    });

    describe('a save of a flow whose sessions wait for approval', () => {
        function waitingSessions(count: number): HttpErrorResponse {
            return new HttpErrorResponse({
                status: 409,
                error: {
                    type: 'client_error',
                    errors: [
                        {
                            code: 'waiting_sessions_exist',
                            detail: 'Sessions of this flow wait for approval.',
                            attr: null,
                            context: { count },
                        },
                    ],
                },
            });
        }
        const WAITING_SESSIONS = waitingSessions(7);
        let confirmWithOptions: ReturnType<typeof vi.spyOn>;

        beforeEach(() => {
            confirmWithOptions = vi.spyOn(TestBed.inject(ConfirmationDialogService), 'confirmWithOptions');
            // An unsaved note: the save has something to send.
            const note: GraphNoteModel = {
                ...mapGraphNoteToModel(RESTORED_GRAPH.graph_note_list![0]),
                backendId: null,
            };
            flowService.setFlow({ nodes: [note], connections: [], storageFilePermissions: [] });
        });

        function save(): void {
            liveCanvas()!.save.emit(flowService.getFlowState());
            fixture.detectChanges();
        }

        it('shows how many sessions wait and, once confirmed, sends the save again asking to stop them', () => {
            confirmWithOptions.mockReturnValue(of({ confirmed: true, checked: false }));
            flowsApi['bulkSaveGraph']
                .mockReturnValueOnce(throwError(() => WAITING_SESSIONS))
                .mockReturnValueOnce(of(graphDto({ save_version: 2 })));

            save();

            expect(confirmWithOptions).toHaveBeenCalledOnce();
            expect(confirmWithOptions.mock.calls[0][0]).toMatchObject({
                message: '7 sessions of this flow are waiting for approval. Continuing stops them.',
            });
            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(2);
            const [first, second] = flowsApi['bulkSaveGraph'].mock.calls.map(
                (call) => call[1] as Record<string, unknown>
            );
            expect(first['stop_waiting_sessions']).toBeUndefined();
            expect(second).toEqual({ ...first, stop_waiting_sessions: true });
            expect(toast['warning']).not.toHaveBeenCalled();
        });

        it('sends nothing more when the dialog is cancelled, and the changes stay unsaved', () => {
            confirmWithOptions.mockReturnValue(of({ confirmed: false, checked: false }));
            flowsApi['bulkSaveGraph'].mockReturnValueOnce(throwError(() => WAITING_SESSIONS));

            save();

            expect(confirmWithOptions).toHaveBeenCalledOnce();
            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(component.hasUnsavedChangesSignal()).toBe(true);
        });

        it('still reads a 409 without that code as a save by another user', () => {
            flowsApi['bulkSaveGraph'].mockReturnValueOnce(throwError(() => new HttpErrorResponse({ status: 409 })));

            save();

            expect(confirmWithOptions).not.toHaveBeenCalled();
            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(toast['warning']).toHaveBeenCalledOnce();
        });
    });

    describe('a save the backend refuses for fields of its nodes', () => {
        const SENT = 'Use {context._x}';
        const REFUSED = "Placeholder '{context._x}' is not allowed.";
        let saveErrors: NodeSaveErrorsStore;

        function canvasTask(): TaskNodeModel {
            return flowService.nodes().find((node): node is TaskNodeModel => node.backendId === liveTask.id)!;
        }

        function refusal(attr: string | null = 'task_node_list.0.instructions'): HttpErrorResponse {
            return new HttpErrorResponse({
                status: 400,
                error: {
                    type: 'validation_error',
                    errors: [{ code: 'invalid', detail: REFUSED, attr, context: null }],
                },
            });
        }

        beforeEach(() => {
            saveErrors = TestBed.inject(NodeSaveErrorsStore);
            flowsApi['getGraphById'].mockReturnValue(
                of(graphDto({ start_node_list: [liveStart], task_node_list: [liveTask] }))
            );
            component.refreshCurrentFlow();
            flowService.updateNode({ ...canvasTask(), data: { ...canvasTask().data, instructions: SENT } });
        });

        it('holds the errors of a refused one-node save too, until that node saves', () => {
            const sidePanel = TestBed.inject(SidePanelService);
            flowsApi['bulkSaveGraph'].mockReturnValueOnce(throwError(() => refusal()));

            sidePanel.requestSaveNode(canvasTask());

            expect(saveErrors.fieldMessages(canvasTask().id, 'instructions', SENT)).toEqual([REFUSED]);

            flowService.updateNode({ ...canvasTask(), data: { ...canvasTask().data, instructions: 'Use {topic}' } });
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        start_node_list: [liveStart],
                        task_node_list: [{ ...liveTask, instructions: 'Use {topic}' }],
                    })
                )
            );
            sidePanel.requestSaveNode(canvasTask());

            expect(saveErrors.errors().size).toBe(0);
        });

        it.each([
            [
                'a server error without a message',
                new HttpErrorResponse({ status: 500, error: null }),
                "Couldn't save the flow. Something went wrong on the server.",
            ],
            [
                'a refusal with the reason the server gave',
                new HttpErrorResponse({
                    status: 400,
                    error: {
                        type: 'client_error',
                        errors: [{ code: 'unknown', detail: 'The flow is locked.', attr: null, context: null }],
                    },
                }),
                "Couldn't save the flow. The flow is locked.",
            ],
            [
                'an approver change refused for lack of Flows:Use, with the reason the server gave',
                new HttpErrorResponse({
                    status: 403,
                    error: {
                        type: 'client_error',
                        errors: [
                            {
                                code: 'approvers_need_run_permission',
                                detail: 'Changing approvers needs permission to run this flow.',
                                attr: null,
                                context: null,
                            },
                        ],
                    },
                }),
                expect.stringContaining('Changing approvers needs permission to run this flow.'),
            ],
        ])('states %s when a save fails', (_case, error, expected) => {
            flowsApi['bulkSaveGraph'].mockReturnValue(throwError(() => error));

            component.onGraphSave(flowService.getFlowState());

            expect(toast['error']).toHaveBeenCalledOnce();
            expect(toast['error'].mock.calls[0][0]).toEqual(expected);
            expect(component.hasUnsavedChanges()).toBe(true);
        });

        it.each([
            ['no action when a full save is refused for a connection', 'full', 'edge_list.0.start_node_id', undefined],
            [
                'its details when a full save is refused for a node',
                'full',
                'task_node_list.0.instructions',
                'View details',
            ],
            ['no action when a one-node save is refused for the flow as a whole', 'one-node', null, undefined],
            [
                'its details when a one-node save is refused for the node',
                'one-node',
                'task_node_list.0.instructions',
                'View details',
            ],
        ])('offers %s', (_case, save, attr, action) => {
            flowsApi['bulkSaveGraph'].mockReturnValue(throwError(() => refusal(attr)));

            if (save === 'full') {
                component.onGraphSave(flowService.getFlowState());
            } else {
                TestBed.inject(SidePanelService).requestSaveNode(canvasTask());
            }

            // Without an error on a node, the issues panel the action opens has nothing to list.
            expect(toast['error']).toHaveBeenCalledOnce();
            expect(toast['error'].mock.calls[0][3]?.action?.label).toBe(action);
        });

        it.each([
            ['a full save', () => component.onGraphSave(flowService.getFlowState())],
            ['a one-node save', () => TestBed.inject(SidePanelService).requestSaveNode(canvasTask())],
        ])('holds no errors when %s is refused after another flow loaded', (_case, save) => {
            const inFlight = new Subject<GraphDto>();
            flowsApi['bulkSaveGraph'].mockReturnValue(inFlight);
            save();

            flowsApi['getGraphById'].mockReturnValue(of(graphDto({ id: 2, start_node_list: [liveStart] })));
            paramMap$.next(convertToParamMap({ id: '2' }));
            fixture.detectChanges();
            inFlight.error(refusal());

            expect(saveErrors.errors().size).toBe(0);
        });
    });

    describe('graph node counter', () => {
        // The graph has issued numbers up to 12 (nodes since deleted); the canvas only holds #1.
        const counterGraph = graphDto({ python_node_list: [livePython], node_number_seq: 12 });
        let nextRouteId = 200;
        const livePythonNode = () => flowService.getFlowState().nodes.find((node) => node.type === NodeType.PYTHON)!;
        const nodeById = (id: string) => flowService.getFlowState().nodes.find((node) => node.id === id)!;

        function openFlow(graph: GraphDto): void {
            flowsApi['getGraphById'].mockReturnValue(of(graph));
            paramMap$.next(convertToParamMap({ id: String(nextRouteId++) }));
            fixture.detectChanges();
        }

        afterEach(() => localStorage.clear());

        it('numbers a new node after the loaded graph counter, not after the canvas', () => {
            openFlow(counterGraph);

            expect(flowService.getNextNodeNumber()).toBe(13);
        });

        it('takes the number a single-node save gave a new node, and continues from the counter it returns', () => {
            openFlow(counterGraph);
            const flow = flowService.getFlowState();
            flowService.setFlow({
                ...flow,
                nodes: [...flow.nodes, { ...livePythonNode(), id: 'new-python', backendId: null, nodeNumber: 4 }],
            });
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        python_node_list: [livePython, { ...livePython, id: 40, node_number: 13 }],
                        node_number_seq: 30,
                    })
                )
            );

            TestBed.inject(SidePanelService).requestSaveNode(nodeById('new-python'));

            expect(nodeById('new-python')).toEqual(expect.objectContaining({ backendId: 40, nodeNumber: 13 }));
            expect(flowService.getNextNodeNumber()).toBe(31);
            expect(component.hasUnsavedChangesSignal()).toBe(false);
        });

        describe('decision-table grid layouts, stored per node number', () => {
            beforeEach(() => localStorage.clear());

            it('moves an unsaved table off the number a single-node save gave another, each layout with it', () => {
                openFlow(counterGraph);
                const table = mapClassificationDecisionTableNodeToModel(liveClassificationTable);
                const flow = flowService.getFlowState();
                flowService.setFlow({
                    ...flow,
                    nodes: [
                        ...flow.nodes,
                        { ...table, id: 'table-a', backendId: null, nodeNumber: 13 },
                        { ...table, id: 'table-b', backendId: null, nodeNumber: 14 },
                    ],
                });
                localStorage.setItem('cdt-grid-state-1_13', 'layout of A');
                localStorage.setItem('cdt-grid-state-1_14', 'layout of B');
                // Only B is saved; the server numbers it from its counter: #13, the number A shows.
                flowsApi['bulkSaveGraph'].mockReturnValue(
                    of(
                        graphDto({
                            save_version: 2,
                            python_node_list: [livePython],
                            classification_decision_table_node_list: [
                                { ...liveClassificationTable, id: 42, node_number: 13 },
                            ],
                            node_number_seq: 13,
                        })
                    )
                );

                TestBed.inject(SidePanelService).requestSaveNode(nodeById('table-b'));

                expect(nodeById('table-b')).toEqual(expect.objectContaining({ backendId: 42, nodeNumber: 13 }));
                expect(nodeById('table-a')).toEqual(expect.objectContaining({ backendId: null, nodeNumber: 14 }));
                expect(localStorage.getItem('cdt-grid-state-1_13')).toBe('layout of B');
                expect(localStorage.getItem('cdt-grid-state-1_14')).toBe('layout of A');
                expect(component.hasUnsavedChangesSignal()).toBe(true);
            });

            it('keeps the layout key of a saved table when an unsaved table showing its number moves off it', () => {
                const graph = graphDto({
                    python_node_list: [livePython],
                    classification_decision_table_node_list: [{ ...liveClassificationTable, id: 31, node_number: 13 }],
                    node_number_seq: 13,
                });
                openFlow(graph);
                const flow = flowService.getFlowState();
                const unsavedTable = {
                    ...mapClassificationDecisionTableNodeToModel(liveClassificationTable),
                    id: 'unsaved-table',
                    backendId: null,
                    nodeNumber: 13,
                };
                flowService.setFlow({ ...flow, nodes: [...flow.nodes, unsavedTable] });
                localStorage.setItem('cdt-grid-state-1_13', 'layout of the saved table');
                flowsApi['bulkSaveGraph'].mockReturnValue(of({ ...graph, save_version: 2 }));

                TestBed.inject(SidePanelService).requestSaveNode({ ...livePythonNode(), node_name: 'Renamed' });

                expect(nodeById('unsaved-table').nodeNumber).toBe(14);
                expect(localStorage.getItem('cdt-grid-state-1_13')).toBe('layout of the saved table');
            });

            it('never writes a new table layout over the key a saved table without a server number shows', () => {
                // A saved table the server never numbered: the loader shows it #13, past the canvas, which
                // the counter (12) has not issued yet; its layout is stored under that number.
                const unnumberedTable = { ...liveClassificationTable, id: 30, node_number: null };
                openFlow(
                    graphDto({
                        python_node_list: [{ ...livePython, node_number: 12 }],
                        classification_decision_table_node_list: [unnumberedTable],
                        node_number_seq: 12,
                    })
                );
                expect(flowService.getFlowState().nodes.find((node) => node.backendId === 30)!.nodeNumber).toBe(13);
                localStorage.setItem('cdt-grid-state-1_13', 'layout of the saved table');
                const flow = flowService.getFlowState();
                const newTable = {
                    ...mapClassificationDecisionTableNodeToModel(liveClassificationTable),
                    id: 'new-table',
                    backendId: null,
                    nodeNumber: 14,
                };
                flowService.setFlow({ ...flow, nodes: [...flow.nodes, newTable] });
                localStorage.setItem('cdt-grid-state-1_14', 'layout of the new table');
                // The server numbers the new table from its counter: #13, the number the saved one shows.
                flowsApi['bulkSaveGraph'].mockReturnValue(
                    of(
                        graphDto({
                            save_version: 2,
                            python_node_list: [{ ...livePython, node_number: 12 }],
                            classification_decision_table_node_list: [
                                unnumberedTable,
                                { ...liveClassificationTable, id: 41, node_number: 13 },
                            ],
                            node_number_seq: 13,
                        })
                    )
                );

                component.onGraphSave(flowService.getFlowState());

                expect(localStorage.getItem('cdt-grid-state-1_13')).toBe('layout of the saved table');
            });

            it('keeps the grid layout of a new decision table the save renumbers', () => {
                openFlow(counterGraph);
                const flow = flowService.getFlowState();
                const unsavedCdt = {
                    ...mapClassificationDecisionTableNodeToModel(liveClassificationTable),
                    id: 'new-cdt',
                    backendId: null,
                    nodeNumber: 4,
                };
                flowService.setFlow({ ...flow, nodes: [...flow.nodes, unsavedCdt] });
                localStorage.setItem('cdt-grid-state-1_4', '{"widths":{"group_name":240}}');
                flowsApi['bulkSaveGraph'].mockReturnValue(
                    of(
                        graphDto({
                            save_version: 2,
                            python_node_list: [livePython],
                            classification_decision_table_node_list: [
                                { ...liveClassificationTable, id: 41, node_number: 13 },
                            ],
                            node_number_seq: 13,
                        })
                    )
                );

                component.onGraphSave(flowService.getFlowState());

                expect(localStorage.getItem('cdt-grid-state-1_13')).toBe('{"widths":{"group_name":240}}');
            });
        });
    });

    describe('node authorship for the details dialog', () => {
        const grace = { id: 9, display_name: 'Grace Hopper', avatar_url: null };
        const pythonGraph = graphDto({ python_node_list: [livePython] });
        let nextRouteId = 100;

        // The page's own store, which the live canvas's side panel reads.
        const pageStore = (): NodeAuthorshipStore => fixture.debugElement.injector.get(NodeAuthorshipStore);
        const livePythonNode = () => flowService.getFlowState().nodes.find((node) => node.type === NodeType.PYTHON)!;

        function openFlow(graph: GraphDto): void {
            flowsApi['getGraphById'].mockReturnValue(of(graph));
            paramMap$.next(convertToParamMap({ id: String(nextRouteId++) }));
            fixture.detectChanges();
        }

        it.each([
            ['a flow save', () => component.onGraphSave(flowService.getFlowState())],
            [
                'a single-node save from the side panel',
                () => TestBed.inject(SidePanelService).requestSaveNode({ ...livePythonNode(), node_name: 'Renamed' }),
            ],
        ])('shows the fresh last editor after %s, from the save response', (_case, save) => {
            openFlow(pythonGraph);
            makeLiveFlowDirty();
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        python_node_list: [
                            { ...livePython, last_edited_by: grace, last_edited_at: '2026-10-06T10:00:00Z' },
                        ],
                    })
                )
            );

            save();

            expect(pageStore().authorshipOf(livePythonNode())).toEqual(
                expect.objectContaining({ last_edited_by: grace, last_edited_at: '2026-10-06T10:00:00Z' })
            );
        });

        it("gives a node re-created by undo after its deletion was saved the new row's authorship", () => {
            openFlow(pythonGraph);
            const deletedNode = livePythonNode();
            flowsApi['bulkSaveGraph'].mockReturnValue(of(graphDto({ save_version: 2, python_node_list: [] })));
            flowService.setFlow({ nodes: [], connections: [], storageFilePermissions: [] });
            component.onGraphSave(flowService.getFlowState());

            // Undo brings the node back with the id of the row the save deleted.
            flowService.setFlow({ nodes: [deletedNode], connections: [], storageFilePermissions: [] });
            const recreatedRow = {
                ...livePython,
                id: 40,
                created_by: grace,
                created_at: '2026-10-06T11:00:00Z',
                last_edited_by: grace,
                last_edited_at: '2026-10-06T11:00:00Z',
            };
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(graphDto({ save_version: 3, python_node_list: [recreatedRow] }))
            );
            component.onGraphSave(flowService.getFlowState());

            const recreatedNode = livePythonNode();
            expect(recreatedNode.backendId).toBe(40);
            expect(pageStore().authorshipOf(recreatedNode)).toEqual({
                created_by: grace,
                created_at: '2026-10-06T11:00:00Z',
                last_edited_by: grace,
                last_edited_at: '2026-10-06T11:00:00Z',
            });
            expect(pageStore().authorshipOf({ type: NodeType.PYTHON, backendId: livePython.id })).toEqual(
                expect.objectContaining({ created_by: null, last_edited_by: null })
            );
        });

        it('takes the rename response as the whole graph: fresh rows win, nodes it no longer lists are dropped', () => {
            openFlow(graphDto({ python_node_list: [livePython], task_node_list: [liveTask] }));

            component.onFlowEdited(
                graphDto({
                    name: 'Renamed',
                    python_node_list: [{ ...livePython, last_edited_by: grace }],
                    task_node_list: [],
                })
            );

            expect(
                pageStore().authorshipOf({ type: NodeType.PYTHON, backendId: livePython.id }).last_edited_by
            ).toEqual(grace);
            expect(pageStore().authorshipOf({ type: NodeType.TASK, backendId: liveTask.id })).toEqual({
                created_by: null,
                created_at: null,
                last_edited_by: null,
                last_edited_at: null,
            });
        });
    });

    describe('a refused flow save', () => {
        function refuseWith(status: number, error: object): void {
            flowsApi['bulkSaveGraph'].mockReturnValue(throwError(() => new HttpErrorResponse({ status, error })));
        }

        beforeEach(() => {
            flowsApi['getGraphById'].mockReturnValue(
                of(graphDto({ start_node_list: [liveStart], python_node_list: [livePython] }))
            );
            component.refreshCurrentFlow();
            const python = flowService.nodes().find((node) => node.backendId === livePython.id)!;
            flowService.updateNode({ ...python, node_name: 'Renamed' });
        });

        it('still tells about a failed save of a flow the page has left', () => {
            const answer = new Subject<GraphDto>();
            flowsApi['bulkSaveGraph'].mockReturnValue(answer);
            component.onGraphSave(flowService.getFlowState());
            flowsApi['getGraphById'].mockReturnValue(of(graphDto({ id: 2, start_node_list: [liveStart] })));
            paramMap$.next(convertToParamMap({ id: '2' }));
            fixture.detectChanges();

            answer.error(new HttpErrorResponse({ status: 500, statusText: 'Server Error' }));

            expect(toast['error']).toHaveBeenCalledWith(expect.stringContaining("Couldn't save the flow"));
        });

        it('leaves a plain 403 to the interceptor, which reloads the permissions, and toasts nothing itself', () => {
            refuseWith(403, errorEnvelope('permission_denied', 'You do not have access.'));

            component.onGraphSave(flowService.getFlowState());

            const [, , context] = flowsApi['bulkSaveGraph'].mock.calls[0] as [number, unknown, HttpContext];
            const plainForbidden = new HttpErrorResponse({
                status: 403,
                error: errorEnvelope('permission_denied', 'You do not have access.'),
            });
            expect(wasHandledByForbiddenInterceptor(plainForbidden, context)).toBe(true);
            expect(toast['error']).not.toHaveBeenCalled();
        });
    });

    describe('flow files in a single-node save', () => {
        const SAVED_ROWS: FlowFilePermission[] = [{ storage_file: 5, actions: ['list', 'read'] }];
        const WIDENED_ROWS: FlowFilePermission[] = [{ storage_file: 5, actions: ['list', 'read', 'update'] }];

        const canvasPython = () => flowService.nodes().find((node) => node.backendId === livePython.id)!;

        function sentPayload(): Record<string, unknown> {
            return flowsApi['bulkSaveGraph'].mock.calls[0][1] as Record<string, unknown>;
        }

        beforeEach(() => {
            flowsApi['getGraphById'].mockReturnValue(
                of(
                    graphDto({
                        start_node_list: [liveStart],
                        python_node_list: [livePython],
                        storage_file_permissions: SAVED_ROWS,
                    })
                )
            );
            component.refreshCurrentFlow();
        });

        it('sends the changed flow files with the node, and the flow is saved after', () => {
            flowService.setStorageFilePermissions(WIDENED_ROWS);
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        start_node_list: [liveStart],
                        python_node_list: [{ ...livePython, node_name: 'Renamed' }],
                        storage_file_permissions: WIDENED_ROWS,
                    })
                )
            );

            TestBed.inject(SidePanelService).requestSaveNode({ ...canvasPython(), node_name: 'Renamed' });

            expect(sentPayload()['storage_file_permissions']).toEqual(WIDENED_ROWS);
            expect(sentPayload()['python_node_list']).toEqual([
                expect.objectContaining({ id: livePython.id, node_name: 'Renamed' }),
            ]);
            expect(component.hasUnsavedChanges()).toBe(false);
        });

        it('leaves the flow files out when they did not change', () => {
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        start_node_list: [liveStart],
                        python_node_list: [{ ...livePython, node_name: 'Renamed' }],
                        storage_file_permissions: SAVED_ROWS,
                    })
                )
            );

            TestBed.inject(SidePanelService).requestSaveNode({ ...canvasPython(), node_name: 'Renamed' });

            expect(sentPayload()).not.toHaveProperty('storage_file_permissions');
        });
    });

    // The server drops a pick with its row; a pick the editor kept would be sent with the next save and refuse it.
    describe('a node pick of a flow file a save removed', () => {
        const REPORTS_ROW: FlowFilePermission = { storage_file: 5, actions: ['list', 'read'] };
        const INVOICES_ROW: FlowFilePermission = { storage_file: 31, actions: ['read'] };

        const canvasPython = () => flowService.nodes().find((node) => node.backendId === livePython.id)!;

        beforeEach(() => {
            flowsApi['getGraphById'].mockReturnValue(
                of(
                    graphDto({
                        start_node_list: [liveStart],
                        python_node_list: [{ ...livePython, graph_storage_file_permissions: [5, 31] }],
                        storage_file_permissions: [REPORTS_ROW, INVOICES_ROW],
                    })
                )
            );
            component.refreshCurrentFlow();
        });

        it('is dropped from the canvas and the saved baseline, so the next save never sends it', () => {
            flowsApi['bulkSaveGraph'].mockReturnValue(
                of(
                    graphDto({
                        save_version: 2,
                        start_node_list: [liveStart],
                        python_node_list: [{ ...livePython, graph_storage_file_permissions: [5] }],
                        storage_file_permissions: [REPORTS_ROW],
                    })
                )
            );
            flowService.setStorageFilePermissions([REPORTS_ROW]);

            component.onGraphSave(flowService.getFlowState());

            expect((canvasPython() as PythonNodeModel).graphStorageFilePermissions).toEqual([5]);
            expect(component.hasUnsavedChanges()).toBe(false);

            flowsApi['bulkSaveGraph'].mockReturnValue(of(graphDto({ save_version: 3 })));
            makeLiveFlowDirty();
            component.onGraphSave(flowService.getFlowState());

            const nextSave = flowsApi['bulkSaveGraph'].mock.calls[1][1] as Record<string, Record<string, unknown>[]>;
            const sentPicks = (nextSave['python_node_list'] ?? []).flatMap(
                (item) => (item['graph_storage_file_permissions'] as number[] | undefined) ?? []
            );
            expect(sentPicks).not.toContain(31);
        });
    });

    // Extracting moves nodes into a new flow; the rows their surfaces use go with them, or the move is refused.
    describe('extract to subflow of an agent node not saved yet', () => {
        const SUMMARY_URL = '/api/graphs/1/storage-access-summary/';
        const FINANCE_ROW: FlowFilePermission = {
            storage_file: 60,
            actions: ['read'],
            reference_names: { storage_file: 'finance/' },
        };
        const SUBFLOW = graphDto({ id: 5, uuid: 'subflow-uuid', name: 'Finance', save_version: 1 });
        /** The agent node `Accountant` as the parent's save creates it: a surface asking for `finance/`. */
        const SAVED_ACCOUNTANT: AgentNode = {
            ...UNEDITED_NODE,
            uuid: '00000000-0000-4000-8000-000000000061',
            id: 61,
            graph: 1,
            metadata: {},
            node_number: 1,
            node_name: 'Accountant',
            input_map: {},
            output_variable_path: null,
            agent_definition: 3,
            surface_list: [51],
            inline_surface: null,
            tasks: [
                {
                    id: 610,
                    name: 'Reconcile',
                    order: 0,
                    instructions: 'Reconcile the books',
                    output_schema: {},
                    context_tasks: [],
                },
            ],
        };

        /** `GET graphs/1/storage-access-summary/`: the reader holds View on `finance/`; each listed agent node asks for it or not. */
        function summary(agentNodes: { id: number; requested: boolean }[]): FlowStorageAccessSummary {
            return {
                storage_file_permissions: [
                    {
                        storage_file: 60,
                        reference_names: { storage_file: 'finance/' },
                        actions: ['read'],
                        entity_actions_allowed: ['read'],
                        used_by: [],
                    },
                ],
                nodes: agentNodes.map(({ id, requested }) => ({
                    node_type: 'agent_node',
                    id,
                    node_name: 'Accountant',
                    is_file_access_locked: false,
                    surface_file_requests: requested
                        ? [
                              {
                                  storage_file: 60,
                                  reference_names: { storage_file: 'finance/' },
                                  requested_actions: ['read'],
                                  given_actions: ['read'],
                              },
                          ]
                        : [],
                })),
            };
        }

        function answerSummaryRequests(answer: FlowStorageAccessSummary): void {
            for (const request of TestBed.inject(HttpTestingController).match(SUMMARY_URL)) {
                if (!request.cancelled) request.flush(answer);
            }
        }

        beforeEach(() => {
            flowsApi['getGraphById'].mockReturnValue(of(graphDto({ storage_file_permissions: [FINANCE_ROW] })));
            component.refreshCurrentFlow();
            // As of the last save the flow has no agent node.
            answerSummaryRequests(summary([]));
            vi.spyOn(TestBed.inject(CdkDialog), 'open').mockReturnValue({
                closed: of(SUBFLOW),
            } as unknown as DialogRef<unknown, unknown>);
            flowsApi['bulkSaveGraph'].mockImplementation((graphId: number) =>
                of(
                    graphId === SUBFLOW.id
                        ? { ...SUBFLOW, save_version: 2 }
                        : graphDto({
                              save_version: 2,
                              agent_node_list: [SAVED_ACCOUNTANT],
                              storage_file_permissions: [FINANCE_ROW],
                          })
                )
            );
        });

        it('judges the node on what its surfaces ask for once the parent save created it: the row goes with it', () => {
            const accountant = mapAgentNodeToModel(SAVED_ACCOUNTANT);
            const unsavedTasks = accountant.data.tasks.map((task) => ({ ...task, id: undefined }));
            flowService.setFlow({
                ...flowService.getFlowState(),
                nodes: [
                    {
                        ...accountant,
                        id: 'new-accountant',
                        backendId: null,
                        data: { ...accountant.data, tasks: unsavedTasks },
                    },
                ],
            });

            component.onExtractToSubflow(new Set(['new-accountant']));
            // The summary of the saved parent: the agent node created by step 1 asks for `finance/`.
            answerSummaryRequests(summary([{ id: SAVED_ACCOUNTANT.id, requested: true }]));

            const subflowSave = flowsApi['bulkSaveGraph'].mock.calls.find(([graphId]) => graphId === SUBFLOW.id);
            expect(subflowSave?.[1]).toEqual(
                expect.objectContaining({
                    storage_file_permissions: [expect.objectContaining({ storage_file: 60, actions: ['read'] })],
                })
            );
        });
    });

    describe("the open flow's own actions", () => {
        it('makes the editor read-only and saves nothing on a flow the user may only view, whatever the role', () => {
            flowsApi['getGraphById'].mockReturnValue(
                of(graphDto({ start_node_list: [liveStart], entity_actions_allowed: [ActionCode.Read] }))
            );
            component.refreshCurrentFlow();

            component.onGraphSave(flowService.getFlowState());

            expect(TestBed.inject(FlowReadOnlyService).isReadOnly()).toBe(true);
            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
        });
    });

    describe('trigger nodes and the Run permission on this flow', () => {
        const savedWebhook = liveGraph.webhook_trigger_node_list![0];
        const savedSchedule = liveGraph.schedule_trigger_node_list![0];
        let nextRouteId = 600;

        function openFlow(graph: GraphDto): void {
            flowsApi['getGraphById'].mockReturnValue(of(graph));
            paramMap$.next(convertToParamMap({ id: String(nextRouteId++) }));
            fixture.detectChanges();
        }

        function nodeOfType<T extends FlowModel['nodes'][number]>(type: NodeType): T {
            return flowService.nodes().find((node) => node.type === type) as T;
        }

        function savedPayload(): Record<string, unknown[]> {
            return flowsApi['bulkSaveGraph'].mock.calls.at(-1)![1] as Record<string, unknown[]>;
        }

        /** As the canvas does it when the user saves. */
        function saveLiveFlow(): void {
            liveCanvas()!.save.emit(flowService.getFlowState());
        }

        it.each([
            [
                'rewritten for a user who can run flows, leaving the flow to be saved',
                true,
                'Once on 05 Oct 2026 at 14-30',
                true,
            ],
            [
                'kept for a user who cannot run flows, so the flow stays clean',
                false,
                'Once on 05 Oct 2026 at 14:30',
                false,
            ],
        ])('a legacy "at HH:MM" once-schedule name is %s', (_case, canRun, shownName, unsaved) => {
            canRunFlows.set(canRun);
            openFlow(
                graphDto({
                    schedule_trigger_node_list: [{ ...savedSchedule, node_name: 'Once on 05 Oct 2026 at 14:30' }],
                })
            );

            expect(nodeOfType(NodeType.SCHEDULE_TRIGGER).node_name).toBe(shownName);
            expect(header().saveStatus() === 'unsaved').toBe(unsaved);
        });

        describe('unpacking a subflow', () => {
            const SUBFLOW_ID = 40;
            const parentGraph = graphDto({
                subgraph_node_list: [{ ...liveGraph.subgraph_node_list![0], subgraph: SUBFLOW_ID }],
            });
            const subflowWithoutTriggers = graphDto({
                id: SUBFLOW_ID,
                python_node_list: [{ ...livePython, graph: SUBFLOW_ID, node_name: 'Sub python' }],
            });
            const subflowWithTrigger = graphDto({
                ...subflowWithoutTriggers,
                webhook_trigger_node_list: [{ ...savedWebhook, graph: SUBFLOW_ID, node_name: 'Sub webhook' }],
                edge_list: [
                    {
                        id: 9,
                        graph: SUBFLOW_ID,
                        start_node_id: savedWebhook.id,
                        end_node_id: livePython.id,
                        metadata: {},
                    },
                ],
            });
            let refusal: ReturnType<typeof vi.spyOn>;
            let confirmWithOptions: ReturnType<typeof vi.spyOn>;

            beforeEach(() => {
                openFlow(parentGraph);
                // The canvas loads the secrets the user can see; here the user may use the one the subflow's code reads.
                vi.spyOn(TestBed.inject(SecretsStorageService), 'canUseSecret').mockImplementation(
                    (secretId) => secretId === livePython.python_code.secrets![0].id
                );
                // Used by this flow only. An allowed unpack still asks whether to also move the subflow to the
                // Recycle Bin; unless a test answers otherwise, the user unpacks and leaves that box clear.
                flowsApi['getSubflowUsage'] = vi
                    .fn()
                    .mockReturnValue(of({ parent_flow_ids: [1], parent_flows: [{ id: 1, name: 'Current' }] }));
                const dialogs = TestBed.inject(ConfirmationDialogService);
                refusal = vi.spyOn(dialogs, 'confirm').mockReturnValue(of<ConfirmationResult>('close'));
                confirmWithOptions = vi
                    .spyOn(dialogs, 'confirmWithOptions')
                    .mockReturnValue(of({ confirmed: true, checked: false }));
            });

            function unpack(subflow: GraphDto): void {
                flowsApi['getGraphById'].mockReturnValue(of(subflow));
                flowsApi['bulkSaveGraph'].mockClear();
                // The canvas stub declares no unpackSubflow output, so the handler its (unpackSubflow) binding calls
                // is called directly.
                component.onUnpackSubflow(nodeOfType(NodeType.SUBGRAPH).id);
            }

            it('brings in the trigger nodes for a user who can run flows, and deletes the unused subflow when told to', () => {
                confirmWithOptions.mockReturnValue(of({ confirmed: true, checked: true }));

                unpack(subflowWithTrigger);

                expect(savedPayload()['webhook_trigger_node_list']).toHaveLength(1);
                expect(savedPayload()['edge_list']).toHaveLength(1);
                expect(flowsStorage.bulkDelete).toHaveBeenCalledWith([SUBFLOW_ID]);
                expect(refusal).not.toHaveBeenCalled();
            });

            it.each([
                ['trigger nodes', subflowWithTrigger],
                [
                    'a Human approval node',
                    graphDto({
                        ...subflowWithoutTriggers,
                        human_approval_node_list: [
                            { ...liveHumanApproval, graph: SUBFLOW_ID, approved_next_node_id: null },
                        ],
                    }),
                ],
            ])(
                'refuses a subflow with %s without Use, before asking anything, and changes nothing',
                (_case, subflow) => {
                    canRunFlows.set(false);
                    // Used elsewhere too: the usage question would come next, but the refusal comes first.
                    flowsApi['getSubflowUsage'].mockReturnValue(
                        of({
                            parent_flow_ids: [1, 77],
                            parent_flows: [
                                { id: 1, name: 'Current' },
                                { id: 77, name: 'Other' },
                            ],
                        })
                    );
                    const flowBefore = flowService.getFlowState();

                    unpack(subflow);

                    expect(refusal).toHaveBeenCalledOnce();
                    expect(flowsApi['getSubflowUsage']).not.toHaveBeenCalled();
                    expect(confirmWithOptions).not.toHaveBeenCalled();
                    expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
                    expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                    expect(flowService.getFlowState()).toEqual(flowBefore);
                }
            );

            it('unpacks a subflow without trigger nodes for a user without Use', () => {
                canRunFlows.set(false);
                confirmWithOptions.mockReturnValue(of({ confirmed: true, checked: true }));

                unpack(subflowWithoutTriggers);

                expect(refusal).not.toHaveBeenCalled();
                expect(savedPayload()['python_node_list']).toEqual([
                    expect.objectContaining({ node_name: 'Sub python' }),
                ]);
                expect(flowsStorage.bulkDelete).toHaveBeenCalledWith([SUBFLOW_ID]);
            });

            it('asks about a subflow used elsewhere, and keeps it unless told to delete it', () => {
                flowsApi['getSubflowUsage'].mockReturnValue(
                    of({
                        parent_flow_ids: [1, 77],
                        parent_flows: [
                            { id: 1, name: 'Current' },
                            { id: 77, name: 'Other' },
                        ],
                    })
                );

                unpack(subflowWithTrigger);

                expect(confirmWithOptions).toHaveBeenCalledOnce();
                const [{ checkbox }] = confirmWithOptions.mock.calls[0] as [ConfirmationDialogData];
                expect(checkbox?.label).toBe('Also delete the subflow (will break other flows that use it)');
                expect(checkbox?.checked).toBeFalsy();
                expect(savedPayload()['webhook_trigger_node_list']).toHaveLength(1);
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
            });

            it('refuses a subflow whose code reads a secret the user cannot see, like a paste, and changes nothing', () => {
                const subflowWithHiddenSecret = graphDto({
                    ...subflowWithoutTriggers,
                    python_node_list: [
                        {
                            ...livePython,
                            graph: SUBFLOW_ID,
                            node_name: 'Sub python',
                            python_code: { ...livePython.python_code, secrets: [{ id: null, name: 'PAYROLL_KEY' }] },
                        },
                    ],
                });
                const flowBefore = flowService.getFlowState();

                unpack(subflowWithHiddenSecret);

                expect(toast['warning']).toHaveBeenCalledExactlyOnceWith(
                    `Nothing was unpacked. 1 node was not unpacked. ${SECRET_CODE_COPY_NEEDS_USE_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
                expect(flowsApi['getSubflowUsage']).not.toHaveBeenCalled();
                expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                expect(flowService.getFlowState()).toEqual(flowBefore);
                expect(toast['success']).not.toHaveBeenCalled();
            });

            it('refuses a subflow with a node whose agent the user cannot see, and changes nothing', () => {
                const subflowWithHiddenAgent = graphDto({
                    ...subflowWithoutTriggers,
                    agent_node_list: [
                        {
                            ...liveAgent,
                            graph: SUBFLOW_ID,
                            agent_definition: 9,
                            reference_names: { agent_definition: 'Payroll' },
                        },
                    ],
                });
                // The page loaded the agents the user can see with the parent flow: none, so not agent 9.
                const flowBefore = flowService.getFlowState();

                unpack(subflowWithHiddenAgent);

                expect(toast['warning']).toHaveBeenCalledExactlyOnceWith(
                    `Nothing was unpacked. 1 node was not unpacked. ${HIDDEN_REFERENCES_MESSAGE}`,
                    6000,
                    'bottom-right'
                );
                expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                expect(flowService.getFlowState()).toEqual(flowBefore);
            });

            it('still asks when the only other flow using the subflow is hidden, naming it', () => {
                flowsApi['getSubflowUsage'].mockReturnValue(
                    of({
                        parent_flow_ids: [1],
                        parent_flows: [
                            { id: 1, name: 'Current' },
                            { id: null, name: 'Secret flow' },
                        ],
                    })
                );

                unpack(subflowWithTrigger);

                expect(confirmWithOptions).toHaveBeenCalledWith(
                    expect.objectContaining({ message: expect.stringContaining('Secret flow') })
                );
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
            });
        });

        describe('a schedule the backend switches off while saving', () => {
            beforeEach(() => {
                openFlow(graphDto({ schedule_trigger_node_list: [{ ...savedSchedule, is_active: true }] }));
                const schedule = nodeOfType<ScheduleTriggerNodeModel>(NodeType.SCHEDULE_TRIGGER);
                flowService.updateNode({ ...schedule, node_name: 'Nightly' });
                flowsApi['bulkSaveGraph'].mockReturnValue(
                    of(
                        graphDto({
                            save_version: 2,
                            schedule_trigger_node_list: [{ ...savedSchedule, node_name: 'Nightly', is_active: false }],
                        })
                    )
                );
                saveLiveFlow();
            });

            it('takes the backend value on the canvas and in the saved baseline, leaving the flow clean', () => {
                expect(nodeOfType<ScheduleTriggerNodeModel>(NodeType.SCHEDULE_TRIGGER).data.isActive).toBe(false);
                expect(header().saveStatus() === 'unsaved').toBe(false);
            });

            it('sends no schedule update with the next save', () => {
                saveLiveFlow();

                expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(2);
                expect(savedPayload()['schedule_trigger_node_list']).toEqual([]);
            });
        });

        describe('a schedule the backend changes while the flow is open', () => {
            beforeEach(() => {
                openFlow(graphDto({ schedule_trigger_node_list: [{ ...savedSchedule, is_active: true }] }));
                canRunFlows.set(false);
                // As the open schedule panel does after reading the node back from the backend.
                TestBed.inject(ScheduleTriggerRuntimeService).apply(nodeOfType(NodeType.SCHEDULE_TRIGGER).id, {
                    isActive: false,
                    nextRunDateTime: '2026-10-14T09:00:00',
                    currentRuns: savedSchedule.current_runs + 1,
                    // A run-once start missed while the scheduler was down: the backend switched the schedule off.
                    missedRunAt: '2026-10-13T09:00:00',
                });
            });

            it('is not an unsaved change', () => {
                const schedule = nodeOfType<ScheduleTriggerNodeModel>(NodeType.SCHEDULE_TRIGGER);
                expect(schedule.data.isActive).toBe(false);
                expect(schedule.data.missedRunAt).toBe('2026-10-13T09:00:00');
                expect(component.hasUnsavedChangesSignal()).toBe(false);
                expect(header().saveStatus() === 'unsaved').toBe(false);
            });

            it('is not in the next save, which a user without Use can therefore send', () => {
                saveLiveFlow();

                expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
                expect(savedPayload()['schedule_trigger_node_list']).toEqual([]);
            });
        });

        describe('saving without the Run permission', () => {
            const webhookGraph = graphDto({ webhook_trigger_node_list: [savedWebhook] });

            beforeEach(() => canRunFlows.set(false));

            function expectSaveRefused(): void {
                expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
                expect(header().saveStatus() === 'unsaved').toBe(true);
                expect(header().isSaving()).toBe(false);
            }

            it('refuses to send a new trigger node, keeping the unsaved changes', () => {
                const created: WebhookTriggerNodeModel = {
                    ...mapWebhookTriggerNodeToModel(savedWebhook),
                    backendId: null,
                };
                flowService.setFlow({ ...flowService.getFlowState(), nodes: [created] });

                saveLiveFlow();

                expectSaveRefused();
            });

            it('refuses a trigger node that undo brought back after its deletion was saved', () => {
                openFlow(webhookGraph);
                const webhook = nodeOfType<WebhookTriggerNodeModel>(NodeType.WEBHOOK_TRIGGER);
                flowService.setFlow({ ...flowService.getFlowState(), nodes: [] });
                flowsApi['bulkSaveGraph'].mockReturnValue(of(graphDto({ save_version: 2 })));
                saveLiveFlow();
                flowsApi['bulkSaveGraph'].mockClear();

                flowService.setFlow({ ...flowService.getFlowState(), nodes: [webhook] });
                saveLiveFlow();

                expectSaveRefused();
            });

            it('refuses the single-node save of a trigger node from its panel', () => {
                openFlow(webhookGraph);
                const webhook = nodeOfType<WebhookTriggerNodeModel>(NodeType.WEBHOOK_TRIGGER);

                TestBed.inject(SidePanelService).requestSaveNode({ ...webhook, node_name: 'Renamed webhook' });

                expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
            });
        });
    });

    describe('single-node save', () => {
        let sidePanelService: SidePanelService;
        let note: GraphNoteModel;

        beforeEach(() => {
            sidePanelService = TestBed.inject(SidePanelService);
            note = mapGraphNoteToModel(RESTORED_GRAPH.graph_note_list![0]);
            flowService.setFlow({ nodes: [note], connections: [], storageFilePermissions: [] });
        });

        it('sends nothing in a read-only editor and clears the saving state', () => {
            canUpdateFlows.set(false);

            sidePanelService.requestSaveNode(note);

            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
            expect(sidePanelService.savingNodeId()).toBeNull();
        });

        it('sends nothing for a node deleted while its save waited behind a full save', () => {
            const fullSave = new Subject<GraphDto>();
            flowService.setFlow({ nodes: [{ ...note, backendId: null }], connections: [], storageFilePermissions: [] });
            flowsApi['bulkSaveGraph'].mockReturnValueOnce(fullSave);
            component.onGraphSave(flowService.getFlowState());

            sidePanelService.requestSaveNode({ ...note, backendId: null, node_name: 'Renamed note' });
            flowService.setFlow({ nodes: [], connections: [], storageFilePermissions: [] });
            fullSave.next(graphDto({ save_version: 2, graph_note_list: RESTORED_GRAPH.graph_note_list }));
            fullSave.complete();

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(sidePanelService.savingNodeId()).toBeNull();
            expect(flowService.nodes()).toEqual([]);
        });
    });

    it('saves a python code timeout above the maximum for the backend to lower, so a lowered maximum never blocks a save', () => {
        const aboveMaximum = TEST_EXECUTION_TIMEOUT_LIMITS.maxSeconds! + 600;
        flowsApi['getGraphById'].mockReturnValue(of(graphDto({ python_node_list: [livePython] })));
        component.refreshCurrentFlow();
        const python = flowService.nodes().find((node) => node.backendId === livePython.id) as PythonNodeModel;
        flowService.updateNode({ ...python, data: { ...python.data, execution_timeout: aboveMaximum } });

        component.onGraphSave(flowService.getFlowState());

        const payload = flowsApi['bulkSaveGraph'].mock.calls[0][1] as Record<string, unknown>;
        expect(payload['python_node_list']).toEqual([
            expect.objectContaining({
                id: livePython.id,
                python_code: expect.objectContaining({ execution_timeout: aboveMaximum }),
            }),
        ]);
    });

    it('saves a trigger node test run first, then starts the run at the id the save gave it, with the shown payload', () => {
        const savedWebhook: GetWebhookTriggerNodeRequest = {
            id: 21,
            uuid: '00000000-0000-4000-8000-000000000021',
            graph: 1,
            node_number: 1,
            node_name: 'Webhook Trigger #1',
            python_code: { id: 5, code: 'def main(trigger_payload): pass', entrypoint: 'main' },
            input_map: {},
            output_variable_path: null,
            webhook_trigger_path: '',
            metadata: {},
            webhook_trigger: null,
            test_payload: {},
            created_at: '2026-01-01T00:00:00Z',
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
        };
        // Added since the last save: its backend id only exists once the run has saved the flow.
        const webhookNode: WebhookTriggerNodeModel = { ...mapWebhookTriggerNodeToModel(savedWebhook), backendId: null };
        flowService.setFlow({ ...flowService.getFlowState(), nodes: [webhookNode] });
        flowsApi['bulkSaveGraph'].mockReturnValue(
            of(graphDto({ save_version: 2, webhook_trigger_node_list: [savedWebhook] }))
        );
        runGraph['runTestSession'].mockReturnValue(of({ session_id: 7 }));

        TestBed.inject(FlowTestRunService).request('webhook-trigger', webhookNode.id, { id: '104' });

        expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
        expect(runGraph['runTestSession']).toHaveBeenCalledExactlyOnceWith({
            graph_id: 1,
            node_type: 'webhook-trigger',
            node_id: 21,
            payload: { id: '104' },
        });
        expect(runSessionSse.startStream).toHaveBeenCalledWith('7');
    });

    it('keeps the old save_version after another user saved a flow with unsaved edits, so the next save is rejected', () => {
        flowsApi['getGraphById'].mockClear();
        makeLiveFlowDirty();

        TestBed.inject(GraphCollaborationWsService).graphSaved$.next({
            type: 'graph_saved',
            graph_id: 1,
            new_save_version: 2,
            saved_by: { user_id: 7, display_name: 'Another user' },
            saved_at: '',
        });
        fixture.detectChanges();

        expect(flowsApi['getGraphById']).not.toHaveBeenCalled();
        component.onGraphSave(flowService.getFlowState());
        expect(flowsApi['bulkSaveGraph'].mock.calls[0][1].save_version).toBe(1);
    });

    it('keeps an edit the backend refused unsaved, then sends the fixed field and drops the errors once it saves', () => {
        const sent = 'Use {context._x}';
        const refused = "Placeholder '{context._x}' is not allowed.";
        const saveErrors = TestBed.inject(NodeSaveErrorsStore);
        const canvasTask = () =>
            flowService.nodes().find((node): node is TaskNodeModel => node.backendId === liveTask.id)!;
        const editInstructions = (instructions: string) =>
            flowService.updateNode({ ...canvasTask(), data: { ...canvasTask().data, instructions } });
        flowsApi['getGraphById'].mockReturnValue(
            of(graphDto({ start_node_list: [liveStart], task_node_list: [liveTask] }))
        );
        component.refreshCurrentFlow();
        editInstructions(sent);
        flowsApi['bulkSaveGraph'].mockReturnValueOnce(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 400,
                        error: {
                            type: 'validation_error',
                            errors: [
                                {
                                    code: 'invalid',
                                    detail: refused,
                                    attr: 'task_node_list.0.instructions',
                                    context: null,
                                },
                            ],
                        },
                    })
            )
        );

        component.onGraphSave(flowService.getFlowState());

        expect(saveErrors.fieldMessages(canvasTask().id, 'instructions', sent)).toEqual([refused]);
        expect(canvasTask().data.instructions).toBe(sent);
        expect(component.hasUnsavedChanges()).toBe(true);

        editInstructions('Use {topic}');
        flowsApi['bulkSaveGraph'].mockReturnValue(
            of(
                graphDto({
                    save_version: 2,
                    start_node_list: [liveStart],
                    task_node_list: [{ ...liveTask, instructions: 'Use {topic}' }],
                })
            )
        );
        component.onGraphSave(flowService.getFlowState());

        const retried = flowsApi['bulkSaveGraph'].mock.calls[1][1] as { task_node_list: { instructions: string }[] };
        expect(retried.task_node_list.map((item) => item.instructions)).toEqual(['Use {topic}']);
        expect(saveErrors.errors().size).toBe(0);
        expect(component.hasUnsavedChanges()).toBe(false);
    });

    it('sends a new node its shown number as a hint, then takes the number and id the save gave it', () => {
        // The graph has issued numbers up to 12 (nodes since deleted); the new node shows #4.
        flowsApi['getGraphById'].mockReturnValue(of(graphDto({ python_node_list: [livePython], node_number_seq: 12 })));
        paramMap$.next(convertToParamMap({ id: '200' }));
        fixture.detectChanges();
        const flow = flowService.getFlowState();
        const saved = flow.nodes.find((node) => node.type === NodeType.PYTHON)!;
        flowService.setFlow({
            ...flow,
            nodes: [...flow.nodes, { ...saved, id: 'new-python', backendId: null, nodeNumber: 4 }],
        });
        flowsApi['bulkSaveGraph'].mockReturnValue(
            of(
                graphDto({
                    save_version: 2,
                    python_node_list: [livePython, { ...livePython, id: 40, node_number: 13 }],
                    node_number_seq: 13,
                })
            )
        );

        component.onGraphSave(flowService.getFlowState());

        const payload = flowsApi['bulkSaveGraph'].mock.calls[0][1] as Record<string, unknown>;
        expect(payload['python_node_list']).toEqual([
            expect.objectContaining({ id: null, temp_id: 'new-python', node_number_hint: 4 }),
        ]);
        expect(flowService.getFlowState().nodes.find((node) => node.id === 'new-python')).toEqual(
            expect.objectContaining({ backendId: 40, nodeNumber: 13 })
        );
        expect(flowService.getNextNodeNumber()).toBe(14);
        expect(component.hasUnsavedChangesSignal()).toBe(false);
    });

    it('without Use on flows, refuses to send a changed trigger node but still saves its deletion', () => {
        const savedWebhook = liveGraph.webhook_trigger_node_list![0];
        canRunFlows.set(false);
        flowsApi['getGraphById'].mockReturnValue(of(graphDto({ webhook_trigger_node_list: [savedWebhook] })));
        paramMap$.next(convertToParamMap({ id: '500' }));
        fixture.detectChanges();
        const webhook = flowService.nodes().find((node) => node.type === NodeType.WEBHOOK_TRIGGER)!;

        flowService.updateNode({ ...webhook, node_name: 'Renamed webhook' });
        liveCanvas()!.save.emit(flowService.getFlowState());

        expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
        expect(component.hasUnsavedChangesSignal()).toBe(true);

        flowService.setFlow({ ...flowService.getFlowState(), nodes: [] });
        liveCanvas()!.save.emit(flowService.getFlowState());

        expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
        const payload = flowsApi['bulkSaveGraph'].mock.calls[0][1] as { deleted: Record<string, unknown> };
        expect(payload.deleted['webhook_trigger_node_ids']).toEqual([savedWebhook.id]);
    });

    it('sends a node save queued behind the full save that created it as an update with its new id, as the canvas holds it', () => {
        const savedNote = RESTORED_GRAPH.graph_note_list![0];
        // Added since the last save: the full save below is what creates it on the server.
        const unsavedNote: GraphNoteModel = { ...mapGraphNoteToModel(savedNote), backendId: null };
        flowService.setFlow({ nodes: [unsavedNote], connections: [], storageFilePermissions: [] });
        const fullSave = new Subject<GraphDto>();
        flowsApi['bulkSaveGraph']
            .mockReturnValueOnce(fullSave)
            .mockReturnValueOnce(of(graphDto({ save_version: 3, graph_note_list: [savedNote] })));
        component.onGraphSave(flowService.getFlowState());

        TestBed.inject(SidePanelService).requestSaveNode({ ...unsavedNote, node_name: 'Renamed note' });
        expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
        // Edited again while its save waits behind the full save.
        flowService.updateNode({ ...flowService.nodes()[0], node_name: 'Renamed again' });
        fullSave.next(graphDto({ save_version: 2, graph_note_list: [savedNote] }));
        fullSave.complete();

        expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(2);
        const payload = flowsApi['bulkSaveGraph'].mock.calls[1][1] as Record<string, unknown>;
        expect(payload).toEqual(expect.objectContaining({ save_version: 2 }));
        expect(payload['graph_note_list']).toEqual([
            expect.objectContaining({ id: savedNote.id, node_name: 'Renamed again' }),
        ]);
        expect(JSON.stringify(payload)).not.toContain('temp_id');
    });

    it('refuses to save a python code whose timeout is below the minimum', () => {
        flowsApi['getGraphById'].mockReturnValue(of(graphDto({ python_node_list: [livePython] })));
        component.refreshCurrentFlow();
        const python = flowService.nodes().find((node) => node.backendId === livePython.id) as PythonNodeModel;
        flowService.updateNode({ ...python, data: { ...python.data, execution_timeout: 0 } });

        component.onGraphSave(flowService.getFlowState());

        expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
        expect(toast['error']).toHaveBeenCalledOnce();
    });

    it('hands the task ids an agent save assigned to the right tasks, even after a task was inserted while it was in flight', () => {
        const savedAgent: AgentNode = {
            ...UNEDITED_NODE,
            uuid: '00000000-0000-4000-8000-000000000041',
            id: 50,
            metadata: {},
            node_number: 1,
            node_name: 'Agent #1',
            input_map: {},
            output_variable_path: null,
            agent_definition: 3,
            surface_list: [],
            inline_surface: null,
            tasks: [
                { id: 500, name: 'Existing', order: 0, instructions: 'Do it', output_schema: {}, context_tasks: [] },
            ],
        };
        const agent = () =>
            flowService.nodes().find((node): node is AgentNodeModel => node.backendId === savedAgent.id)!;
        const setTasks = (tasks: AgentNodeTaskUi[]) =>
            flowService.updateNode({ ...agent(), data: { ...agent().data, tasks } });
        const newTask = (tempId: string): AgentNodeTaskUi => ({
            tempId,
            name: tempId,
            instructions: `Run ${tempId}`,
            output_schema: {},
            contextRefs: [],
        });
        flowsApi['getGraphById'].mockReturnValue(of(graphDto({ agent_node_list: [savedAgent] })));
        component.refreshCurrentFlow();
        const [existing] = agent().data.tasks;
        setTasks([existing, newTask('added')]);
        const fullSave = new Subject<GraphDto>();
        flowsApi['bulkSaveGraph'].mockReturnValue(fullSave);
        component.onGraphSave(flowService.getFlowState());

        setTasks([newTask('inserted'), ...agent().data.tasks]);
        fullSave.next(
            graphDto({
                save_version: 2,
                agent_node_list: [
                    {
                        ...savedAgent,
                        tasks: [
                            ...savedAgent.tasks,
                            {
                                id: 501,
                                name: 'added',
                                order: 1,
                                instructions: 'Run added',
                                output_schema: {},
                                context_tasks: [],
                            },
                        ],
                    },
                ],
            })
        );
        fullSave.complete();

        expect(agent().data.tasks.map(({ tempId, id }) => ({ tempId, id }))).toEqual([
            { tempId: 'inserted', id: undefined },
            { tempId: existing.tempId, id: 500 },
            { tempId: 'added', id: 501 },
        ]);
    });

    describe('save queue and explanation saves', () => {
        const SPAM = { text: 'Bins spam', fingerprint: 'f-spam', generatedBy: 'gpt-4o-mini' };
        const SPAM_AGAIN = { text: 'Bins spam, take two', fingerprint: 'f-spam', generatedBy: 'gpt-4o-mini' };
        const REFUND = { text: 'Routes refunds', fingerprint: 'f-refund', generatedBy: 'gpt-4o-mini' };

        let store: CdtExplanationStoreService;

        function cdtDto(id: number, name: string, routeCode: string): GetClassificationDecisionTableNodeRequest {
            return {
                ...UNEDITED_NODE,
                uuid: '00000000-0000-4000-8000-000000000042',
                id,
                graph: 1,
                node_number: id,
                node_name: name,
                pre_python_code: null,
                pre_input_map: {},
                pre_output_variable_path: null,
                post_python_code: null,
                post_input_map: {},
                post_output_variable_path: null,
                prompt_configs: [],
                default_llm_config: null,
                default_next_node_id: null,
                next_error_node_id: null,
                condition_groups: [
                    {
                        id: id * 10,
                        classification_decision_table_node: id,
                        group_name: name,
                        order: 1,
                        expression: 'score > 0.9',
                        prompt: null,
                        manipulation: null,
                        continue_flag: false,
                        route_code: routeCode,
                        dock_visible: true,
                        field_expressions: {},
                        field_manipulations: {},
                    },
                ],
                metadata: { position: { x: 0, y: 0 } },
            };
        }

        const CDT_GRAPH = graphDto({
            save_version: 1,
            node_number_seq: 22,
            classification_decision_table_node_list: [cdtDto(21, 'Triage', 'spam'), cdtDto(22, 'Refunds', 'refund')],
        });

        beforeEach(() => {
            localStorage.clear();
            store = TestBed.inject(CdtExplanationStoreService);
            flowsApi['getGraphById'].mockReturnValue(of(CDT_GRAPH));
            component.refreshCurrentFlow();
            vi.useFakeTimers();
        });

        afterEach(() => {
            vi.useRealTimers();
            localStorage.clear();
        });

        function table(backendId: number): ClassificationDecisionTableNodeModel {
            const node = flowService.nodes().find((candidate) => candidate.backendId === backendId);
            if (node?.type !== NodeType.CLASSIFICATION_TABLE) throw new Error(`no table ${backendId}`);
            return node;
        }

        /** What the decision-tree dialog does when an explanation arrives. */
        function explain(backendId: number, stepKey: string, explanation: CdtExplanation): void {
            const node = table(backendId);
            store
                .forNode({
                    nodeId: node.id,
                    backendId,
                    retainedStepKeys: new Set(['rule:route:spam', 'rule:route:refund']),
                })
                .set(stepKey, explanation);
        }

        /** An explanation save that has been sent and not answered yet. */
        function explanationSaveInFlight(): Subject<{ explanations: CdtExplanations; save_version: number }> {
            const explanationSave = new Subject<{ explanations: CdtExplanations; save_version: number }>();
            explanationsApi.saveExplanations.mockReturnValueOnce(explanationSave);
            explain(21, 'rule:route:spam', SPAM);
            vi.advanceTimersByTime(NODE_AUTOSAVE_WAIT_MS);
            return explanationSave;
        }

        it('persists only the explanations, never unsaved table edits on the same node', () => {
            explanationsApi.saveExplanations.mockReturnValue(
                of({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 })
            );
            const node = table(21);
            const rows = node.data.table.condition_groups.map((row) => ({ ...row, expression: 'score > 0.5' }));
            flowService.updateNode({
                ...node,
                data: { ...node.data, table: { ...node.data.table, condition_groups: rows } },
            });

            explain(21, 'rule:route:spam', SPAM);
            vi.advanceTimersByTime(NODE_AUTOSAVE_WAIT_MS);

            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
            expect(explanationsApi.saveExplanations).toHaveBeenCalledExactlyOnceWith(21, {
                save_version: 1,
                explanations: { 'rule:route:spam': SPAM },
            });
            expect(table(21).data.table.condition_groups[0].expression).toBe('score > 0.5');
            expect(component.hasUnsavedChanges()).toBe(true);
        });

        it('holds a full save until an in-flight explanation save answers, then sends the save_version it returned', () => {
            const explanationSave = explanationSaveInFlight();

            component.onGraphSave(flowService.getFlowState());
            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();

            explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
            explanationSave.complete();

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(flowsApi['bulkSaveGraph'].mock.calls[0][1]).toEqual(expect.objectContaining({ save_version: 2 }));
        });

        it('drops a full save queued for a flow the user navigated away from, leaving the new flow untouched', () => {
            const explanationSave = explanationSaveInFlight();
            component.onGraphSave(flowService.getFlowState());

            flowsApi['getGraphById'].mockReturnValue(
                of(
                    graphDto({
                        id: 2,
                        save_version: 7,
                        classification_decision_table_node_list: [cdtDto(31, 'Other', 'other')],
                    })
                )
            );
            paramMap$.next(convertToParamMap({ id: '2' }));
            fixture.detectChanges();
            explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
            explanationSave.complete();

            expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
            expect(component.versionHistoryGraphSaveVersion()).toBe(7);
            const backendIds = flowService.nodes().map((node) => node.backendId);
            expect(backendIds).toContain(31);
            expect(backendIds).not.toContain(21);
        });

        function waitOutDebounce(): void {
            vi.advanceTimersByTime(NODE_AUTOSAVE_WAIT_MS);
        }

        function deleteTable(backendId: number): void {
            const deleted = table(backendId);
            flowService.setFlow({
                ...flowService.getFlowState(),
                nodes: flowService.nodes().filter((node) => node.id !== deleted.id),
            });
        }

        function announceOtherUsersSave(saveVersion: number): void {
            TestBed.inject(GraphCollaborationWsService).graphSaved$.next({
                type: 'graph_saved',
                graph_id: 1,
                new_save_version: saveVersion,
                saved_by: { user_id: 7, display_name: 'Another user' },
                saved_at: '',
            });
        }

        it('leaves the canvas clean when the explanations were the only change', () => {
            explanationsApi.saveExplanations.mockReturnValue(
                of({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 })
            );

            explain(21, 'rule:route:spam', SPAM);
            expect(component.hasUnsavedChanges()).toBe(true);
            waitOutDebounce();

            expect(component.hasUnsavedChanges()).toBe(false);
            expect(component.versionHistoryGraphSaveVersion()).toBe(2);
        });

        it('collapses a burst on one table into one request carrying the latest explanation', () => {
            explanationsApi.saveExplanations.mockReturnValue(of({ explanations: {}, save_version: 2 }));

            explain(21, 'rule:route:spam', SPAM);
            vi.advanceTimersByTime(500);
            explain(21, 'rule:route:spam', SPAM_AGAIN);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations).toHaveBeenCalledExactlyOnceWith(21, {
                save_version: 1,
                explanations: { 'rule:route:spam': SPAM_AGAIN },
            });
        });

        it('does not let one table swallow another table’s request', () => {
            explanationsApi.saveExplanations
                .mockReturnValueOnce(of({ explanations: {}, save_version: 2 }))
                .mockReturnValueOnce(of({ explanations: {}, save_version: 3 }));

            explain(21, 'rule:route:spam', SPAM);
            vi.advanceTimersByTime(500);
            explain(22, 'rule:route:refund', REFUND);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations.mock.calls.map(([nodeId]) => nodeId)).toEqual([21, 22]);
        });

        it('sends the next save only once the previous one answered, with the save_version it returned', () => {
            const first = new Subject<{ explanations: CdtExplanations; save_version: number }>();
            explanationsApi.saveExplanations
                .mockReturnValueOnce(first)
                .mockReturnValueOnce(of({ explanations: {}, save_version: 3 }));

            explain(21, 'rule:route:spam', SPAM);
            explain(22, 'rule:route:refund', REFUND);
            waitOutDebounce();
            expect(explanationsApi.saveExplanations).toHaveBeenCalledTimes(1);

            first.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
            first.complete();

            expect(explanationsApi.saveExplanations).toHaveBeenCalledTimes(2);
            expect(explanationsApi.saveExplanations.mock.calls[1]).toEqual([
                22,
                { save_version: 2, explanations: { 'rule:route:refund': REFUND } },
            ]);
        });

        it('skips a pending explanation save that a full save already carried', () => {
            flowsApi['bulkSaveGraph'].mockReturnValue(of({ ...CDT_GRAPH, save_version: 2 }));
            explain(21, 'rule:route:spam', SPAM);

            component.onGraphSave(flowService.getFlowState());
            waitOutDebounce();

            expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
            expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
            expect(component.hasUnsavedChanges()).toBe(false);
        });

        it('sends an explanation that arrived during a full save after it, with the new save_version', () => {
            const fullSave = new Subject<GraphDto>();
            flowsApi['bulkSaveGraph'].mockReturnValue(fullSave);
            explanationsApi.saveExplanations.mockReturnValue(
                of({ explanations: { 'rule:route:spam': SPAM }, save_version: 3 })
            );

            component.onGraphSave(flowService.getFlowState());
            explain(21, 'rule:route:spam', SPAM);
            waitOutDebounce();
            expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();

            fullSave.next({ ...CDT_GRAPH, save_version: 2 });
            fullSave.complete();

            // The full save did not carry it, and did not wipe it off the canvas either.
            expect(table(21).explanations).toEqual({ 'rule:route:spam': SPAM });
            expect(explanationsApi.saveExplanations).toHaveBeenCalledExactlyOnceWith(21, {
                save_version: 2,
                explanations: { 'rule:route:spam': SPAM },
            });
            expect(component.hasUnsavedChanges()).toBe(false);
        });

        it('keeps the canvas dirty for the next full save when an explanation save fails', () => {
            explanationsApi.saveExplanations.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 409 })));

            explain(21, 'rule:route:spam', SPAM);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations).toHaveBeenCalledTimes(1);
            expect(component.hasUnsavedChanges()).toBe(true);
            expect(component.versionHistoryGraphSaveVersion()).toBe(1);
        });

        it('sends nothing for a read-only editor', () => {
            canUpdateFlows.set(false);
            const node = table(21);
            flowService.updateNode({ ...node, explanations: { 'rule:route:spam': SPAM } });

            TestBed.inject(SidePanelService).requestCdtExplanationsSave(node.id);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
        });

        it('skips the save of a table deleted before its turn came', () => {
            explanationsApi.saveExplanations.mockReturnValue(of({ explanations: {}, save_version: 2 }));
            explain(21, 'rule:route:spam', SPAM);

            deleteTable(21);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
        });

        it('skips the save of a table deleted while its save waited in the queue, never sending a copy', () => {
            const fullSave = new Subject<GraphDto>();
            flowsApi['bulkSaveGraph'].mockReturnValue(fullSave);
            explanationsApi.saveExplanations.mockReturnValue(of({ explanations: {}, save_version: 3 }));
            component.onGraphSave(flowService.getFlowState());

            explain(21, 'rule:route:spam', SPAM);
            waitOutDebounce();
            deleteTable(21);
            fullSave.next({ ...CDT_GRAPH, save_version: 2 });
            fullSave.complete();

            expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
        });

        it('sends the version it loaded once another user has saved, so the server refuses instead of overwriting', () => {
            explanationsApi.saveExplanations.mockReturnValue(throwError(() => new HttpErrorResponse({ status: 409 })));
            announceOtherUsersSave(3);

            explain(21, 'rule:route:spam', SPAM);
            waitOutDebounce();

            expect(explanationsApi.saveExplanations).toHaveBeenCalledWith(
                21,
                expect.objectContaining({ save_version: 1 })
            );
            expect(component.versionHistoryGraphSaveVersion()).toBe(1);
            expect(component.hasUnsavedChanges()).toBe(true);
        });

        it('keeps the graph outdated when another user saved while its own save was in flight', () => {
            const explanationSave = explanationSaveInFlight();

            announceOtherUsersSave(3);
            explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
            explanationSave.complete();

            expect(component.versionHistoryGraphSaveVersion()).toBe(2);
            // Its node lists still lack what the other user saved.
            expect(flowService.hasSavedGraph()).toBe(false);
        });

        it('sends a version restore once the save before it answered, with the version it returned', () => {
            unsavedChangesDialog.confirm.mockReturnValue(of('dont-save'));
            const explanationSave = explanationSaveInFlight();

            component.onVersionRestoreRequested(VERSION_A);
            expect(flowsApi['restoreGraphVersion']).not.toHaveBeenCalled();

            explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
            explanationSave.complete();

            expect(flowsApi['restoreGraphVersion']).toHaveBeenCalledExactlyOnceWith(VERSION_A.id, false, 2);
        });

        // `flows/:id` reuses the page: a write queued for one flow must neither be sent for, nor
        // land on, the next one.
        describe('another flow loads while a write waits or is in flight', () => {
            const OTHER_GRAPH = graphDto({
                id: 2,
                save_version: 7,
                classification_decision_table_node_list: [cdtDto(31, 'Other', 'other')],
            });

            function openOtherFlow(): void {
                flowsApi['getGraphById'].mockReturnValue(of(OTHER_GRAPH));
                paramMap$.next(convertToParamMap({ id: '2' }));
                fixture.detectChanges();
            }

            function expectOtherFlowShownUntouched(): void {
                const backendIds = flowService.nodes().map((node) => node.backendId);
                expect(component.versionHistoryGraphSaveVersion()).toBe(OTHER_GRAPH.save_version);
                expect(backendIds).toContain(31);
                expect(backendIds).not.toContain(21);
            }

            it('ignores the answer to a full save sent for the flow that was shown', () => {
                const fullSave = new Subject<GraphDto>();
                flowsApi['bulkSaveGraph'].mockReturnValue(fullSave);
                component.onGraphSave(flowService.getFlowState());

                openOtherFlow();
                fullSave.next({ ...CDT_GRAPH, save_version: 2 });
                fullSave.complete();

                expectOtherFlowShownUntouched();
                expect(component.isSaving()).toBe(false);
            });

            it('drops an explanation save queued for the flow that was shown', () => {
                const fullSave = new Subject<GraphDto>();
                flowsApi['bulkSaveGraph'].mockReturnValue(fullSave);
                component.onGraphSave(flowService.getFlowState());
                explain(21, 'rule:route:spam', SPAM);
                waitOutDebounce();

                openOtherFlow();
                fullSave.next({ ...CDT_GRAPH, save_version: 2 });
                fullSave.complete();

                expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
                expectOtherFlowShownUntouched();
            });

            it('drops a version restore queued for the flow that was shown', () => {
                unsavedChangesDialog.confirm.mockReturnValue(of('dont-save'));
                const explanationSave = explanationSaveInFlight();
                component.onVersionRestoreRequested(VERSION_A);

                openOtherFlow();
                explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
                explanationSave.complete();

                expect(flowsApi['restoreGraphVersion']).not.toHaveBeenCalled();
                expect(component.isSaving()).toBe(false);
                expectOtherFlowShownUntouched();
            });

            it('does not load a restored version over the flow opened while it reloaded', () => {
                unsavedChangesDialog.confirm.mockReturnValue(of('dont-save'));
                const reload = new Subject<GraphDto>();
                flowsApi['getGraphById'].mockImplementation((graphId: number) =>
                    graphId === 1 ? reload : of(OTHER_GRAPH)
                );
                component.onVersionRestoreRequested(VERSION_A);

                paramMap$.next(convertToParamMap({ id: '2' }));
                fixture.detectChanges();
                reload.next(RESTORED_GRAPH);
                reload.complete();

                expectOtherFlowShownUntouched();
                expect(component.isCanvasReloading()).toBe(false);
                expect(component.isSaving()).toBe(false);
            });

            it('saves no parent and leaves the other flow’s canvas alone when it loads while an extraction saves the subflow', () => {
                const subflow = graphDto({ id: 5, uuid: 'subflow-uuid', name: 'Spam handling', save_version: 1 });
                vi.spyOn(TestBed.inject(CdkDialog), 'open').mockReturnValue({
                    closed: of(subflow),
                } as unknown as DialogRef<unknown, unknown>);
                const subflowSave = new Subject<GraphDto>();
                flowsApi['bulkSaveGraph'].mockImplementation((graphId: number) =>
                    graphId === subflow.id ? subflowSave : of({ ...CDT_GRAPH, save_version: 2 })
                );
                component.onExtractToSubflow(new Set([table(21).id]));

                openOtherFlow();
                subflowSave.next({ ...subflow, save_version: 2 });
                subflowSave.complete();

                expect(flowsApi['bulkSaveGraph'].mock.calls.map(([graphId]) => graphId)).toEqual([1, subflow.id]);
                expect(component.isSaving()).toBe(false);
                expectOtherFlowShownUntouched();
            });

            // The parent save may have succeeded on the server: the new flow is what its Flow node leads to.
            it('keeps the new flow and leaves the other flow’s canvas alone when it loads while an extraction saves the parent', () => {
                const subflow = graphDto({ id: 5, uuid: 'subflow-uuid', name: 'Spam handling', save_version: 1 });
                vi.spyOn(TestBed.inject(CdkDialog), 'open').mockReturnValue({
                    closed: of(subflow),
                } as unknown as DialogRef<unknown, unknown>);
                const parentSave = new Subject<GraphDto>();
                let parentSaves = 0;
                flowsApi['bulkSaveGraph'].mockImplementation((graphId: number) => {
                    if (graphId === subflow.id) return of({ ...subflow, save_version: 2 });
                    parentSaves++;
                    return parentSaves === 1 ? of({ ...CDT_GRAPH, save_version: 2 }) : parentSave;
                });
                component.onExtractToSubflow(new Set([table(21).id]));

                openOtherFlow();
                parentSave.next({ ...CDT_GRAPH, save_version: 3 });
                parentSave.complete();

                expect(flowsApi['bulkSaveGraph'].mock.calls.map(([graphId]) => graphId)).toEqual([1, subflow.id, 1]);
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                expectOtherFlowShownUntouched();
            });
        });

        describe('extract to subflow', () => {
            const SUBFLOW = graphDto({ id: 5, uuid: 'subflow-uuid', name: 'Spam handling', save_version: 1 });
            let subflowSave: Subject<GraphDto>;

            beforeEach(() => {
                vi.spyOn(TestBed.inject(CdkDialog), 'open').mockReturnValue({
                    closed: of(SUBFLOW),
                } as unknown as DialogRef<unknown, unknown>);
                subflowSave = new Subject<GraphDto>();
                let parentSaves = 0;
                flowsApi['bulkSaveGraph'].mockImplementation((graphId: number) => {
                    if (graphId === SUBFLOW.id) return subflowSave;
                    parentSaves++;
                    return of(
                        parentSaves === 1
                            ? { ...CDT_GRAPH, save_version: 2 }
                            : graphDto({
                                  save_version: 3,
                                  classification_decision_table_node_list: [cdtDto(22, 'Refunds', 'refund')],
                              })
                    );
                });
            });

            function answerSubflowSave(): void {
                subflowSave.next({ ...SUBFLOW, save_version: 2 });
                subflowSave.complete();
            }

            it('saves the subflow and then the parent as one queued save', () => {
                component.onExtractToSubflow(new Set([table(21).id]));

                expect(flowsApi['bulkSaveGraph'].mock.calls.map(([graphId]) => graphId)).toEqual([1, SUBFLOW.id]);
                // The parent still shows the table until the subflow has it.
                expect(table(21)).toBeDefined();

                answerSubflowSave();

                expect(flowsApi['bulkSaveGraph'].mock.calls.map(([graphId]) => graphId)).toEqual([1, SUBFLOW.id, 1]);
                expect(flowsApi['bulkSaveGraph'].mock.calls[2][1]).toEqual(
                    expect.objectContaining({ save_version: 2 })
                );
                expect(flowService.nodes().some((node) => node.backendId === 21)).toBe(false);
                expect(component.isSaving()).toBe(false);
            });

            it('numbers the new subgraph node after the parent graph counter', () => {
                component.onExtractToSubflow(new Set([table(21).id]));
                answerSubflowSave();

                const subgraphNode = flowService.nodes().find((node) => node.type === NodeType.SUBGRAPH);
                expect(subgraphNode?.nodeNumber).toBe(23);
            });

            it('holds an explanation save until it is done, and then sends nothing for the extracted table', () => {
                explanationsApi.saveExplanations.mockReturnValue(of({ explanations: {}, save_version: 4 }));
                component.onExtractToSubflow(new Set([table(21).id]));

                // Explained while the subflow is being saved: the table is still on the canvas.
                explain(21, 'rule:route:spam', SPAM);
                waitOutDebounce();
                expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();

                answerSubflowSave();
                waitOutDebounce();

                expect(flowService.nodes().some((node) => node.backendId === 21)).toBe(false);
                expect(explanationsApi.saveExplanations).not.toHaveBeenCalled();
            });

            it('deletes the new flow when its nodes are refused, and the parent keeps them', () => {
                component.onExtractToSubflow(new Set([table(21).id]));

                subflowSave.error(
                    new HttpErrorResponse({
                        status: 400,
                        error: {
                            type: 'validation_error',
                            errors: [
                                {
                                    code: 'invalid',
                                    detail: 'Unknown task id(s) for this agent node: [900]',
                                    attr: 'agent_node_list.0.tasks',
                                },
                            ],
                        },
                    })
                );

                expect(flowsStorage.bulkDelete).toHaveBeenCalledExactlyOnceWith([SUBFLOW.id]);
                expect(flowService.nodes().some((node) => node.backendId === 21)).toBe(true);
                expect(toast['error']).toHaveBeenCalledExactlyOnceWith(
                    expect.stringContaining('Unknown task id(s) for this agent node: [900]')
                );
            });

            // The server's parent still has the selection: a canvas left showing the Flow node, and the new flow,
            // would make it an orphan in the flows list after a refresh.
            it('puts the selection back on the canvas and deletes the new flow when it saved and the parent save fails', () => {
                // Only toasts of the extraction count, not the one of the refresh in `beforeEach`.
                toast['success'].mockClear();
                component.onExtractToSubflow(new Set([table(21).id]));
                flowsApi['bulkSaveGraph'].mockReturnValue(throwError(() => new HttpErrorResponse({ status: 500 })));

                answerSubflowSave();

                expect(flowsApi['bulkSaveGraph'].mock.calls.map(([graphId]) => graphId)).toEqual([1, SUBFLOW.id, 1]);
                expect(flowService.nodes().some((node) => node.backendId === 21)).toBe(true);
                expect(flowService.nodes().some((node) => node.type === NodeType.SUBGRAPH)).toBe(false);
                expect(flowsStorage.bulkDelete).toHaveBeenCalledExactlyOnceWith([SUBFLOW.id]);
                expect(toast['success']).not.toHaveBeenCalled();
            });

            it('warns, naming the new flow, when deleting it after its nodes were refused does not remove it', () => {
                flowsStorage.bulkDelete.mockReturnValue(
                    of<BulkDeleteResponse>({
                        dry_run: false,
                        deleted_count: 0,
                        deleted_ids: [],
                        deletable_ids: [],
                        not_found_ids: [],
                        skipped: [{ id: SUBFLOW.id, reason: 'protected' }],
                        usage: {},
                    })
                );
                component.onExtractToSubflow(new Set([table(21).id]));

                subflowSave.error(new HttpErrorResponse({ status: 500 }));

                expect(flowsStorage.bulkDelete).toHaveBeenCalledExactlyOnceWith([SUBFLOW.id]);
                expect(toast['warning'].mock.calls.map(([message]) => message)).toEqual([
                    expect.stringContaining('Spam handling'),
                ]);
            });
        });

        describe('unpack a subflow', () => {
            const SUBGRAPH_NODE: SubGraphNode = {
                ...UNEDITED_NODE,
                uuid: '00000000-0000-4000-8000-000000000043',
                id: 41,
                node_number: 1,
                node_name: 'Inner flow',
                graph: 1,
                subgraph: 9,
                subgraph_detail: { id: 9, uuid: 'inner-uuid', name: 'Inner flow', description: '', tags: [] },
                input_map: {},
                output_variable_path: null,
                metadata: {},
            };
            const INNER_FLOW = graphDto({
                id: 9,
                name: 'Inner flow',
                classification_decision_table_node_list: [cdtDto(31, 'Inner', 'inner')],
            });

            let confirmWithOptions: ReturnType<typeof vi.spyOn>;

            function subgraphNodeOnCanvas(): NodeModel | undefined {
                return flowService.nodes().find((node) => node.backendId === SUBGRAPH_NODE.id);
            }

            beforeEach(() => {
                flowsApi['getGraphById'].mockReturnValue(of({ ...CDT_GRAPH, subgraph_node_list: [SUBGRAPH_NODE] }));
                component.refreshCurrentFlow();
                flowsApi['getGraphById'].mockReturnValue(of(INNER_FLOW));
                // Used by this flow only. Unless a test answers otherwise, the user unpacks and ticks the box that
                // also moves the subflow to the Recycle Bin.
                flowsApi['getSubflowUsage'].mockReturnValue(
                    of({ parent_flow_ids: [1], parent_flows: [{ id: 1, name: 'Current' }] })
                );
                confirmWithOptions = vi
                    .spyOn(TestBed.inject(ConfirmationDialogService), 'confirmWithOptions')
                    .mockReturnValue(of({ confirmed: true, checked: true }));
                // Only toasts of the unpack count, not the one of the refresh above.
                toast['success'].mockClear();
            });

            it('asks before unpacking a subflow no other flow uses, and keeps the subflow when the Recycle Bin box is left clear', () => {
                confirmWithOptions.mockReturnValue(of({ confirmed: true, checked: false }));

                component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);

                expect(confirmWithOptions).toHaveBeenCalledOnce();
                const [{ checkbox }] = confirmWithOptions.mock.calls[0] as [ConfirmationDialogData];
                expect(checkbox?.label).toBe('Also move the subflow to the Recycle Bin');
                expect(checkbox?.checked).toBeFalsy();
                expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledExactlyOnceWith(
                    1,
                    expect.objectContaining({
                        classification_decision_table_node_list: expect.arrayContaining([
                            expect.objectContaining({ node_name: 'Inner' }),
                        ]),
                    }),
                    expect.any(HttpContext)
                );
                expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                expect(toast['success']).toHaveBeenCalledExactlyOnceWith(expect.stringContaining('Inner flow'));
                expect(toast['success']).not.toHaveBeenCalledWith(expect.stringMatching(/delet|recycle/i));
            });

            it('moves a subflow no other flow uses to the Recycle Bin when the box is ticked', () => {
                confirmWithOptions.mockReturnValue(of({ confirmed: true, checked: true }));

                component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);

                expect(flowsStorage.bulkDelete).toHaveBeenCalledExactlyOnceWith([9]);
            });

            it.each<[string, ConfirmationResultWithOptions | 'close']>([
                ['cancelled', { confirmed: false, checked: false }],
                ['closed', 'close'],
            ])(
                'saves and deletes nothing when the question about a subflow no other flow uses is %s',
                (_case, answer) => {
                    confirmWithOptions.mockReturnValue(of(answer));

                    component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);

                    expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();
                    expect(flowsStorage.bulkDelete).not.toHaveBeenCalled();
                    expect(subgraphNodeOnCanvas()).toBeDefined();
                }
            );

            it('changes the canvas only once an explanation save in flight has answered, then saves with its version', () => {
                const explanationSave = explanationSaveInFlight();

                component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);

                expect(subgraphNodeOnCanvas()).toBeDefined();
                expect(flowsApi['bulkSaveGraph']).not.toHaveBeenCalled();

                explanationSave.next({ explanations: { 'rule:route:spam': SPAM }, save_version: 2 });
                explanationSave.complete();

                expect(subgraphNodeOnCanvas()).toBeUndefined();
                expect(flowService.nodes().some((node) => node.node_name === 'Inner')).toBe(true);
                expect(flowsApi['bulkSaveGraph']).toHaveBeenCalledTimes(1);
                expect(flowsApi['bulkSaveGraph'].mock.calls[0][1]).toEqual(
                    expect.objectContaining({ save_version: 2 })
                );
                expect(flowsStorage.bulkDelete).toHaveBeenCalledWith([9]);
            });

            it('numbers the inlined nodes after the parent graph counter', () => {
                component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);

                const inlined = flowService.nodes().find((node) => node.node_name === 'Inner');
                // The inner flow numbered it #31; in the parent it takes the next number after #22.
                expect(inlined?.nodeNumber).toBe(23);
            });

            it.each<[string, Partial<BulkDeleteResponse>, number[]]>([
                ['drops the subflow once the delete removes it', { deleted_count: 1, deleted_ids: [9] }, [1, 7]],
                ['drops the subflow the delete finds already gone', { not_found_ids: [9] }, [1, 7]],
                ['keeps the subflow the delete keeps', { skipped: [{ id: 9, reason: 'protected' }] }, [1, 7, 9]],
            ])('the flow list of the node menu %s, and keeps the other flows', (_case, deleteAnswer, listedFlowIds) => {
                // The server's flows: the subflow is still among them when the parent's save re-reads the list.
                let serverFlowIds = [1, 7, 9];
                flowsApi['getGraphsLight'].mockImplementation(() =>
                    of(serverFlowIds.map((id) => ({ id, uuid: `flow-${id}`, name: `Flow ${id}`, description: '' })))
                );
                flowsStorage.bulkDelete.mockImplementation(() => {
                    const answer: BulkDeleteResponse = {
                        dry_run: false,
                        deleted_count: 0,
                        deleted_ids: [],
                        deletable_ids: [],
                        not_found_ids: [],
                        skipped: [],
                        usage: {},
                        ...deleteAnswer,
                    };
                    const gone = [...answer.deleted_ids, ...answer.not_found_ids];
                    serverFlowIds = serverFlowIds.filter((id) => !gone.includes(id));
                    return of(answer);
                });

                component.onUnpackSubflow(subgraphNodeOnCanvas()!.id);
                fixture.detectChanges();

                const flowsInNodeMenu = liveCanvas()!.availableFlows();
                expect(flowsInNodeMenu.map((flow) => flow.id)).toEqual(listedFlowIds);
            });
        });

        it('resolves a single-node save’s references to neighbours by backend id, never a temp id', () => {
            vi.useRealTimers();
            const triage = table(21);
            const refunds = table(22);
            const rows = triage.data.table.condition_groups.map((row) => ({ ...row, next_node: refunds.id }));

            TestBed.inject(SidePanelService).requestSaveNode({
                ...triage,
                data: { ...triage.data, table: { ...triage.data.table, condition_groups: rows } },
            });

            const payload = flowsApi['bulkSaveGraph'].mock.calls[0][1] as Record<string, Record<string, unknown>[]>;
            const [sent] = payload['classification_decision_table_node_list'];
            const [group] = sent['condition_groups'] as Record<string, unknown>[];
            expect(group['next_node_id']).toBe(22);
            expect(group).not.toHaveProperty('next_node_temp_id');
        });
    });
});
