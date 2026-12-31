import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, Component, input, NgZone, NO_ERRORS_SCHEMA, output, Provider, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { FFlowModule, FZoomDirective } from '@foblex/flow';
import {
    ConfirmationDialogService,
    ExecutionTimeoutFieldComponent,
    ExecutionTimeoutFormField,
    JsonEditorComponent,
} from '@shared/components';
import { ActionCode, GetDefaultModelsResponse, NodeType, ResourceCode } from '@shared/models';
import { BinnedModelConfigsService, FullLLMConfig, FullLLMConfigService } from '@shared/services';
import { Observable, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import {
    provideLoadedExecutionTimeoutLimits,
    TEST_EXECUTION_TIMEOUT_LIMITS,
} from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { generatePortsForClassificationDecisionTableNode, generatePortsForNode } from '../../../core/helpers/helpers';
import {
    CdtExplanation,
    CdtExplanations,
    ClassificationDecisionTableData,
} from '../../../core/models/classification-decision-table.model';
import { ConditionGroup } from '../../../core/models/decision-table.model';
import { FlowModel } from '../../../core/models/flow.model';
import { ClassificationDecisionTableNodeModel, NodeModel } from '../../../core/models/node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { CdtExplainApiService } from '../../../services/cdt-explain-api.service';
import { FlowService } from '../../../services/flow.service';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { UndoRedoService } from '../../../services/undo-redo.service';
import { createFlowConnection } from '../../../utils/connection.factory';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from '../../../utils/save/diff';
import { buildBulkSavePayload } from '../../../utils/save/payload';
import { provideChangesTabDiff } from '../../missing-reference-note/missing-reference-note.testing';
import { StorageGrantsFieldComponent } from '../shared/storage-grants-field/storage-grants-field.component';
import { CdtDecisionModelEntryComponent } from './cdt-decision-model-entry/cdt-decision-model-entry.component';
import { CdtDecisionTreeBlockComponent } from './cdt-decision-tree-dialog/cdt-decision-tree-block/cdt-decision-tree-block.component';
import { CdtDecisionTreeDialogComponent } from './cdt-decision-tree-dialog/cdt-decision-tree-dialog.component';
import {
    CdtEnableContinueRequest,
    CdtRuleIdentityEdit,
    ClassificationDecisionTableGridComponent,
} from './classification-decision-table-grid/classification-decision-table-grid.component';
import { ClassificationDecisionTableNodePanelComponent } from './classification-decision-table-node-panel.component';

/**
 * The panel mounted with its real template, the grid and the code editor stubbed (the grid has its own DOM spec).
 * Unknown bindings are errors, not warnings.
 */
/** Stands in for the Monaco-backed editor, which needs a browser runtime the tests do not load. */
@Component({ selector: 'app-code-editor', template: '' })
class CodeEditorStubComponent {
    readonly pythonCode = input<unknown>();
    readonly secretNames = input<unknown>();
    readonly inputMapKeys = input<unknown>();
    readonly readOnly = input(false);
    readonly pythonCodeChange = output<string>();
}

/**
 * Stands in for the grid, with its inputs and outputs: records what the panel hands it
 * and lets a test emit what it emits.
 */
@Component({ selector: 'app-classification-decision-table-grid', template: '' })
class GridStubComponent {
    readonly conditionGroups = input<ConditionGroup[]>([]);
    readonly sections = input<unknown>();
    readonly activeColor = input<unknown>();
    readonly currentNodeId = input<string>();
    readonly storageNodeId = input<unknown>();
    readonly prompts = input<unknown>();
    readonly defaultLlmId = input<unknown>();
    readonly llmConfigs = input<unknown>();
    readonly preInputMapKeys = input<unknown>();
    readonly domainKeys = input<unknown>();
    readonly routePortIdsWithTarget = input<ReadonlySet<string>>(new Set());
    readonly readonly = input(false);
    readonly rowChanges = input<unknown>(null);
    readonly conditionGroupsChange = output<ConditionGroup[]>();
    readonly sectionsChange = output<unknown>();
    readonly enableContinueRequest = output<CdtEnableContinueRequest>();
    readonly ruleIdentityEdit = output<CdtRuleIdentityEdit>();
    readonly promptChange = output<unknown>();
    readonly promptAdd = output<unknown>();
    readonly openPromptLibrary = output<unknown>();
    readonly gridVerticalScroll = output<unknown>();
}

const NODE_ID = 'table1';
const APPROVE_PORT = `${NODE_ID}_decision-route-approve`;

function rule(overrides: Partial<ConditionGroup>): ConditionGroup {
    return {
        group_name: 'Rule',
        group_type: 'simple',
        expression: null,
        conditions: [],
        manipulation: null,
        next_node: null,
        dock_visible: true,
        ...overrides,
    };
}

const CANVAS_ROWS = [
    rule({ group_name: 'Approve', route_code: 'approve', continue_flag: false, next_node: 'py1', order: 1 }),
    rule({ group_name: 'Reject', route_code: 'reject', continue_flag: false, order: 2 }),
];

function tableNode(): ClassificationDecisionTableNodeModel {
    return {
        id: NODE_ID,
        backendId: 21,
        type: NodeType.CLASSIFICATION_TABLE,
        node_name: 'Triage',
        data: { name: 'Triage', table: { condition_groups: CANVAS_ROWS, prompts: {} } },
        position: { x: 0, y: 0 },
        ports: generatePortsForClassificationDecisionTableNode(NODE_ID, CANVAS_ROWS),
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

/** What the grid hands over on confirm: the row ticked, the port's rows without a target. */
function confirmedRows(): ConditionGroup[] {
    return [{ ...CANVAS_ROWS[0], continue_flag: true, next_node: null }, { ...CANVAS_ROWS[1] }];
}

const APPROVE_CONNECTION = createFlowConnection(NODE_ID, 'py1', APPROVE_PORT, 'py1_python-in');
const UNRELATED_CONNECTION = createFlowConnection('py1', 'py2', 'py1_python-out', 'py2_python-in');

/**
 * The panel's real template with the grid and the code editor stubbed. Unknown bindings are errors, not warnings.
 */
function configurePanelTestBed({ isPreview = false, providers = [] as Provider[] } = {}): void {
    TestBed.configureTestingModule({
        errorOnUnknownProperties: true,
        errorOnUnknownElements: true,
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            provideLoadedExecutionTimeoutLimits(),
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
            { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
            {
                provide: FullLLMConfigService,
                useValue: { fullLLMConfigs: signal([]), getFullLLMConfigs: () => of([]) },
            },
            ...providers,
        ],
    });
    TestBed.overrideComponent(ClassificationDecisionTableNodePanelComponent, {
        remove: { imports: [ClassificationDecisionTableGridComponent, CodeEditorComponent] },
        add: { imports: [GridStubComponent, CodeEditorStubComponent] },
    });
}

/** Answers the panel's request for the organization's default models. */
function answerDefaultModels(models: Partial<GetDefaultModelsResponse>): void {
    TestBed.inject(HttpTestingController)
        .expectOne((request) => request.url.endsWith('default-models/'))
        .flush({
            id: 1,
            agent_llm_config: null,
            flow_assistant_llm_config: null,
            cdt_llm_config: null,
            embedding_config: null,
            ...models,
        } satisfies GetDefaultModelsResponse);
}

/** jsdom has no ResizeObserver, which the overflow tooltips rendered here (as in app-select) need. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function renderPanel(node: NodeModel): ComponentFixture<ClassificationDecisionTableNodePanelComponent> {
    const fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
    fixture.componentRef.setInput('node', node);
    fixture.detectChanges();
    return fixture;
}

/** What a bulk save sends for `node` as a new node of the flow. */
function sentTableItem(node: NodeModel): Record<string, unknown> {
    const current: FlowModel = { nodes: [node], connections: [] };
    const idMap = buildUuidToBackendIdMap(current.nodes);
    const payload = buildBulkSavePayload(
        1,
        getNodeDiff({ nodes: [], connections: [] }, current),
        getConnectionDiff({ nodes: [], connections: [] }, current, idMap),
        current,
        idMap,
        1
    );
    return (payload['classification_decision_table_node_list'] as Record<string, unknown>[])[0];
}

describe('ClassificationDecisionTableNodePanelComponent', () => {
    it('enables Continue on a wired route by removing its connection undoably, then adopting the rows', () => {
        configurePanelTestBed();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [tableNode(), pythonNode('py1'), pythonNode('py2')],
            connections: [APPROVE_CONNECTION, UNRELATED_CONNECTION],
        });
        const fixture = renderPanel(flowService.nodes()[0]);
        fixture.componentInstance.conditionGroups.set(CANVAS_ROWS.map((row) => ({ ...row })));
        fixture.detectChanges();
        const grid = fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;
        const connectionIds = (): string[] => flowService.connections().map((connection) => connection.id);

        grid.enableContinueRequest.emit({ portId: APPROVE_PORT, rows: confirmedRows() });
        fixture.detectChanges();

        expect(connectionIds()).toEqual([UNRELATED_CONNECTION.id]);
        expect(grid.conditionGroups()).toEqual(confirmedRows());

        TestBed.inject(UndoRedoService).onUndo();

        expect(connectionIds()).toEqual([APPROVE_CONNECTION.id, UNRELATED_CONNECTION.id]);
    });

    it('carries the explanations of a rule whose route code changes to the new key in the autosave', () => {
        const OLD_KEY = 'rule:route:approve:decision';
        const NEW_KEY = 'rule:route:approved:decision';
        const EXPLAINED: CdtExplanation = { text: 'Approves confident scores', fingerprint: 'f', generatedBy: 'model' };
        const rows = [
            rule({ group_name: 'Approve', route_code: 'approve', expression: 'score > 0.8', order: 1 }),
            rule({ group_name: 'Reject', route_code: 'reject', expression: 'score < 0.2', order: 2 }),
        ];
        localStorage.clear();
        configurePanelTestBed({ providers: [{ provide: CdtExplainApiService, useValue: { explain: vi.fn() } }] });
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...tableNode(),
                    data: { name: 'Triage', table: { condition_groups: rows, prompts: {}, default_llm_config: 7 } },
                    ports: generatePortsForClassificationDecisionTableNode(NODE_ID, rows),
                    explanations: { [OLD_KEY]: EXPLAINED } as CdtExplanations,
                } as unknown as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
        });
        const fixture = renderPanel(flowService.nodes()[0]);
        const panel = fixture.componentInstance;
        const grid = fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;

        // What the grid emits for a typed route code: the edit, then the rows.
        const rowsBefore = panel.conditionGroups();
        const rowsAfter = rowsBefore.map((row, index) =>
            index === 0 ? { ...row, route_code: 'approved' } : { ...row }
        );
        grid.ruleIdentityEdit.emit({ rowsBefore, rowsAfter, rowIndex: 0 });
        grid.conditionGroupsChange.emit(rowsAfter);
        // The shell's autosave runs before the updated canvas node reaches the panel.
        const pushed = panel.onSave();

        expect(pushed?.explanations).toEqual({ [NEW_KEY]: EXPLAINED });
        expect(pushed?.data.table.condition_groups[0].route_code).toBe('approved');
        localStorage.clear();
    });

    it('saves a timeout still being typed on its own code and keeps the stored fields the panel does not edit', () => {
        configurePanelTestBed();
        const node = tableNode();
        const stored = { code: 'def run(): pass', entrypoint: 'run', global_kwargs: { retries: 3 } };
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...node,
                    data: {
                        ...node.data,
                        table: { ...node.data.table, pre_computation: stored, post_computation: stored },
                    },
                } as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
        });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());
        const fixture = renderPanel(flowService.nodes()[0]);
        const panel = fixture.componentInstance;
        panel.setActiveTab('precomputation');
        fixture.detectChanges();

        // Typed, no blur: the panel closes before the input commits.
        const timeout = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'app-execution-timeout-field input'
        )!;
        timeout.value = '00:05:00';
        timeout.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        const table = panel.onSave()?.data.table;
        expect(table?.pre_computation).toMatchObject({ execution_timeout: 300, entrypoint: 'run' });
        expect(table?.pre_computation?.global_kwargs).toEqual({ retries: 3 });
        expect(table?.post_computation?.execution_timeout).toBeUndefined();
        expect(table?.post_computation?.entrypoint).toBe('run');
    });

    it.each([
        { canUseSecrets: false, locked: [true, false] },
        { canUseSecrets: true, locked: [false, false] },
    ])(
        'locks only the code that reads secrets without Secrets:Use (can use: $canUseSecrets)',
        ({ canUseSecrets, locked }) => {
            configurePanelTestBed({
                providers: [
                    {
                        provide: PermissionsService,
                        useValue: {
                            can: (resource: ResourceCode) => resource !== ResourceCode.Secrets || canUseSecrets,
                            canEditSecrets: () => canUseSecrets,
                        },
                    },
                ],
            });
            const node = tableNode();
            const fixture = renderPanel({
                ...node,
                data: {
                    ...node.data,
                    table: {
                        ...node.data.table,
                        pre_computation: { code: 'def main(): pass', secret_ids: [7], secret_names: ['STRIPE_KEY'] },
                        post_computation: { code: 'def main(): pass' },
                    },
                },
            } as ClassificationDecisionTableNodeModel);
            const editorReadOnly = (tab: 'precomputation' | 'postcomputation'): boolean => {
                fixture.componentInstance.activeTab.set(tab);
                fixture.detectChanges();
                return (
                    fixture.debugElement.query(By.directive(CodeEditorStubComponent))
                        .componentInstance as CodeEditorStubComponent
                ).readOnly();
            };

            expect([editorReadOnly('precomputation'), editorReadOnly('postcomputation')]).toEqual(locked);
        }
    );

    it('sends a new decision model entry as a decision model entry with the config its card emits', () => {
        configurePanelTestBed();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({ nodes: [tableNode()], connections: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());
        const fixture = renderPanel(flowService.nodes()[0]);
        const panel = fixture.componentInstance;
        panel.activeTab.set('prompts');
        fixture.detectChanges();

        [...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('.prompt-section-header button')]
            .find((button) => button.textContent?.trim() === 'Decision model')!
            .click();
        fixture.detectChanges();
        (
            fixture.debugElement.query(By.directive(CdtDecisionModelEntryComponent))
                .componentInstance as CdtDecisionModelEntryComponent
        ).promptChange.emit({ decision_config: 7 });

        expect(sentTableItem(panel.onSaveSilently()!)['prompt_configs']).toEqual([
            expect.objectContaining({
                prompt_key: 'Decision model',
                result_variable: 'decision_1',
                kind: 'decision',
                decision_config: 7,
                questions: {},
                llm_config: null,
            }),
        ]);
    });

    it('escapes a prompt name with markup in the delete confirmation, which renders its message as HTML', () => {
        const confirm = vi.fn<(options: { message: string }) => Observable<boolean>>(() => of(false));
        configurePanelTestBed({ providers: [{ provide: ConfirmationDialogService, useValue: { confirm } }] });
        const fixture = renderPanel(tableNode());

        fixture.componentInstance.deletePrompt('<img src=https://example.com/x.gif>');

        const { message } = confirm.mock.calls[0][0];
        expect(message).toContain('&lt;img src=https://example.com/x.gif&gt;');
        expect(message).not.toContain('<img');
    });
});

describe('ClassificationDecisionTableNodePanelComponent — enabling Continue on a wired route code, refused', () => {
    function create(isPreview: boolean): {
        fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
        flowService: FlowService;
        grid: () => GridStubComponent;
    } {
        configurePanelTestBed({ isPreview });
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [tableNode(), pythonNode('py1'), pythonNode('py2')],
            connections: [APPROVE_CONNECTION, UNRELATED_CONNECTION],
        });
        vi.spyOn(TestBed.inject(ToastService), 'error').mockImplementation(() => undefined);
        const fixture = renderPanel(flowService.nodes()[0]);
        fixture.componentInstance.conditionGroups.set(CANVAS_ROWS.map((row) => ({ ...row })));
        fixture.detectChanges();
        const grid = (): GridStubComponent =>
            fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;
        return { fixture, flowService, grid };
    }

    it('keeps the rows unticked when the connection on the port survives the removal', () => {
        const { fixture, flowService, grid } = create(false);
        // The canvas refusing the removal: the connection stays.
        vi.spyOn(flowService, 'deleteSelections').mockImplementation(() => undefined);

        grid().enableContinueRequest.emit({ portId: APPROVE_PORT, rows: confirmedRows() });
        fixture.detectChanges();

        expect(grid().conditionGroups()[0].continue_flag).toBe(false);
    });

    it('neither removes the connection nor ticks the rows in a read-only editor', () => {
        const { fixture, flowService, grid } = create(true);

        grid().enableContinueRequest.emit({ portId: APPROVE_PORT, rows: confirmedRows() });
        fixture.detectChanges();

        expect(flowService.connections().map((connection) => connection.id)).toContain(APPROVE_CONNECTION.id);
        expect(grid().conditionGroups()[0].continue_flag).toBe(false);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — explanations in a read-only editor', () => {
    it('keeps the explanations under the old key when the route code changes', () => {
        const OLD_KEY = 'rule:route:approve:decision';
        const EXPLAINED: CdtExplanation = { text: 'Approves confident scores', fingerprint: 'f', generatedBy: 'model' };
        const rows = [
            rule({ group_name: 'Approve', route_code: 'approve', expression: 'score > 0.8', order: 1 }),
            rule({ group_name: 'Reject', route_code: 'reject', expression: 'score < 0.2', order: 2 }),
        ];
        localStorage.clear();
        configurePanelTestBed({
            isPreview: true,
            providers: [{ provide: CdtExplainApiService, useValue: { explain: vi.fn() } }],
        });
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...tableNode(),
                    data: { name: 'Triage', table: { condition_groups: rows, prompts: {}, default_llm_config: 7 } },
                    ports: generatePortsForClassificationDecisionTableNode(NODE_ID, rows),
                    explanations: { [OLD_KEY]: EXPLAINED } as CdtExplanations,
                } as unknown as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
        });
        const fixture = renderPanel(flowService.nodes()[0]);
        const panel = fixture.componentInstance;
        const grid = fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;

        const rowsBefore = panel.conditionGroups();
        const rowsAfter = rowsBefore.map((row, index) =>
            index === 0 ? { ...row, route_code: 'approved' } : { ...row }
        );
        grid.ruleIdentityEdit.emit({ rowsBefore, rowsAfter, rowIndex: 0 });
        grid.conditionGroupsChange.emit(rowsAfter);

        const canvasNode = flowService.nodes()[0] as ClassificationDecisionTableNodeModel;
        expect(canvasNode.explanations).toEqual({ [OLD_KEY]: EXPLAINED });
        localStorage.clear();
    });
});

describe('ClassificationDecisionTableNodePanelComponent — export and the pre-computation timeout', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
    let panel: ClassificationDecisionTableNodePanelComponent;

    function open(preCode = 'def main(): pass'): void {
        configurePanelTestBed();
        const node = tableNode();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...node,
                    data: {
                        ...node.data,
                        table: {
                            ...node.data.table,
                            pre_computation: { code: preCode },
                            post_computation: { code: 'def main(): pass' },
                        },
                    },
                } as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
        });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());
        fixture = renderPanel(flowService.nodes()[0]);
        panel = fixture.componentInstance;
    }

    /** The field the panel hands the pre-computation timeout input; editing it is what the input does. */
    function preTimeoutField(): ExecutionTimeoutFormField {
        panel.setActiveTab('precomputation');
        fixture.detectChanges();
        return (
            fixture.debugElement.query(By.directive(ExecutionTimeoutFieldComponent))
                .componentInstance as ExecutionTimeoutFieldComponent
        ).field();
    }

    /**
     * Picks `label` in the panel's Export menu. The menu sits in the header template the side-panel shell renders,
     * so this hands the item to the handler that template binds.
     */
    function exportFrom(label: string): void {
        panel.onExportItemSelected(panel.exportFormatItems.find((menuItem) => menuItem.label === label)!);
    }

    /** The export jobs the panel asked the server to start. */
    function cdtExportJobRequests(): unknown[] {
        return TestBed.inject(HttpTestingController)
            .match((request) => request.url.endsWith('classification-decision-table-node/export-jobs/'))
            .map((request) => request.request.body);
    }

    it.each([
        ['JSON', 'json'],
        ['CSV', 'csv'],
    ])('exports the saved table to %s as a job of its own', (label, exportFormat) => {
        open();

        exportFrom(label);

        expect(cdtExportJobRequests()).toEqual([{ ids: [21], export_format: exportFormat }]);
    });

    it.each(['CSV', 'JSON'])('does not export to %s while the flow has unsaved changes', (label) => {
        open();
        const toastWarning = vi.spyOn(TestBed.inject(ToastService), 'warning').mockImplementation(() => undefined);
        const flowService = TestBed.inject(FlowService);
        flowService.updateNode({ ...flowService.nodes()[0], node_name: 'Renamed after the last save' });

        exportFrom(label);

        expect(toastWarning).toHaveBeenCalledTimes(1);
        expect(cdtExportJobRequests()).toEqual([]);
    });

    it('refuses to save a timeout below the minimum', () => {
        open();

        preTimeoutField().edit(TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds - 1);

        expect(panel.onSaveSilently()).toBeNull();
    });

    it('keeps the timeout typed into a block without code, and sends it only once the block has code', () => {
        open('  ');
        preTimeoutField().edit(300);

        const withoutCode = panel.onSaveSilently()!;
        expect(withoutCode.data.table.pre_computation?.execution_timeout).toBe(300);
        expect(sentTableItem(withoutCode)['pre_python_code']).toBeNull();

        panel.onPreCodeChange('x = 1');

        const withCode = panel.onSaveSilently()!;
        expect((sentTableItem(withCode)['pre_python_code'] as Record<string, unknown>)['execution_timeout']).toBe(300);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — storage grant lock per slot', () => {
    /** Pre-code runs with Write, post-code with Read only, as saved on the backend unless `neverSaved`. */
    it.each<{
        case: string;
        files: ActionCode[];
        tab: 'precomputation' | 'postcomputation';
        canvasPreGrants?: { read: boolean; write: boolean; delete: boolean };
        neverSaved?: boolean;
        locked: boolean;
    }>([
        { case: 'the pre-code slot, without Write', files: [ActionCode.Read], tab: 'precomputation', locked: true },
        {
            case: 'the post-code slot, which needs only Read',
            files: [ActionCode.Read],
            tab: 'postcomputation',
            locked: false,
        },
        {
            case: 'the pre-code slot, with every Files permission',
            files: [ActionCode.Read, ActionCode.Create, ActionCode.Update, ActionCode.Delete],
            tab: 'precomputation',
            locked: false,
        },
        {
            case: 'the pre-code slot, its boxes unticked on the canvas but not saved',
            files: [ActionCode.Read],
            tab: 'precomputation',
            canvasPreGrants: { read: false, write: false, delete: false },
            locked: true,
        },
        {
            case: 'the pre-code slot of a node never saved',
            files: [ActionCode.Read],
            tab: 'precomputation',
            neverSaved: true,
            locked: false,
        },
    ])('locks the code editor of $case: $locked', ({ files, tab, canvasPreGrants, neverSaved, locked }) => {
        configurePanelTestBed({
            providers: [
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Files ? files.includes(action) : true,
                        canEditSecrets: () => true,
                        isActivePermissionsLoaded: () => true,
                    },
                },
            ],
        });
        const node = {
            ...tableNode(),
            preStorageGrants: { read: false, write: true, delete: false },
            postStorageGrants: { read: true, write: false, delete: false },
        };
        const canvasNode = canvasPreGrants ? { ...node, preStorageGrants: canvasPreGrants } : node;
        TestBed.inject(FlowService).setFlow({ nodes: [canvasNode], connections: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: neverSaved ? [] : [node], connections: [] });
        const fixture = renderPanel(canvasNode);
        fixture.componentInstance.setActiveTab(tab);
        fixture.detectChanges();

        const editor = fixture.debugElement.query(By.directive(CodeEditorStubComponent))
            .componentInstance as CodeEditorStubComponent;
        const boxes = fixture.debugElement.query(By.directive(StorageGrantsFieldComponent))
            .componentInstance as StorageGrantsFieldComponent;
        expect(editor.readOnly()).toBe(locked);
        // The boxes stay editable, so the user can untick what they lack.
        expect(boxes.readonly()).toBe(false);
    });

    it('locks the storage boxes in a version preview', () => {
        configurePanelTestBed({ isPreview: true });
        const fixture = renderPanel(tableNode());
        fixture.componentInstance.setActiveTab('postcomputation');
        fixture.detectChanges();

        const boxes = fixture.debugElement.query(By.directive(StorageGrantsFieldComponent))
            .componentInstance as StorageGrantsFieldComponent;
        expect(boxes.readonly()).toBe(true);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the pre-computation Input List on save', () => {
    it('saves the filled and the named rows as they are, and leaves out a row added and left empty', () => {
        configurePanelTestBed();
        const node = tableNode();
        const fixture = renderPanel({
            ...node,
            data: {
                ...node.data,
                table: {
                    ...node.data.table,
                    pre_computation: { code: 'def main(): pass', input_map: { text: 'variables.text', topic: '' } },
                },
            },
        } as ClassificationDecisionTableNodeModel);
        fixture.componentInstance.activeTab.set('precomputation');
        fixture.detectChanges();
        const root = fixture.nativeElement as HTMLElement;
        const addInput = root.querySelector<HTMLButtonElement>('.cdt-input-map-wrapper .add-pair-btn')!;

        // One row left as added, one only named.
        addInput.click();
        fixture.detectChanges();
        addInput.click();
        fixture.detectChanges();
        const named = root.querySelectorAll<HTMLInputElement>('.cdt-input-map-wrapper input[formControlName="key"]')[3];
        named.value = 'company';
        named.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(fixture.componentInstance.onSaveSilently()?.data.table.pre_computation?.input_map).toEqual({
            text: 'variables.text',
            topic: '',
            company: 'variables.',
        });
    });
});

describe('ClassificationDecisionTableNodePanelComponent — naming a new decision model entry', () => {
    const DECISION_ENTRY = {
        prompt_text: '',
        llm_config: null,
        output_schema: null,
        variable_mappings: {},
        kind: 'decision' as const,
    };

    function addDecisionEntry(
        prompts: ClassificationDecisionTableNodeModel['data']['table']['prompts']
    ): ClassificationDecisionTableNodePanelComponent {
        configurePanelTestBed();
        const node = tableNode();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [{ ...node, data: { ...node.data, table: { ...node.data.table, prompts } } }],
            connections: [],
        });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());
        const fixture = renderPanel(flowService.nodes()[0]);
        fixture.componentInstance.activeTab.set('prompts');
        fixture.detectChanges();
        [...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('.prompt-section-header button')]
            .find((button) => button.textContent?.trim() === 'Decision model')!
            .click();
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    it('names a further entry after the first free number and keeps its result variable an identifier', () => {
        const panel = addDecisionEntry({
            'Decision model': { ...DECISION_ENTRY, result_variable: 'decision_1' },
            'Decision model 3': { ...DECISION_ENTRY, result_variable: 'decision_2' },
        });

        expect(Object.keys(panel.prompts())).toEqual(['Decision model', 'Decision model 3', 'Decision model 2']);
        expect(panel.prompts()['Decision model 2'].result_variable).toBe('decision_3');
    });

    it('does not reuse a result variable that another entry already holds', () => {
        const panel = addDecisionEntry({ checker: { ...DECISION_ENTRY, result_variable: 'decision_1' } });

        expect(panel.prompts()['Decision model'].result_variable).toBe('decision_2');
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the Default LLM select', () => {
    const TRIAGE_MODEL = 3;
    const ORG_DEFAULT = 6;

    function llmConfig(id: number, name: string): FullLLMConfig {
        const modelName = name.toLowerCase().replaceAll(' ', '-');
        return { id, custom_name: name, modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
    }

    const LLM_CONFIGS = [llmConfig(TRIAGE_MODEL, 'Triage model'), llmConfig(ORG_DEFAULT, 'Org default model')];

    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    /**
     * The live panel on a table with `defaultLlm`, the organization's default table model being `orgDefault`:
     * `'loading'` leaves the defaults request unanswered, `'failed'` answers it with a server error.
     */
    function open(
        defaultLlm: Partial<ClassificationDecisionTableData>,
        orgDefault: number | null | 'loading' | 'failed'
    ): HTMLElement {
        configurePanelTestBed({
            providers: [
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal(LLM_CONFIGS), getFullLLMConfigs: () => of(LLM_CONFIGS) },
                },
            ],
        });
        const node = tableNode();
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...node,
            data: { ...node.data, table: { ...node.data.table, ...defaultLlm } },
        } as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();
        if (orgDefault === 'failed') {
            TestBed.inject(HttpTestingController)
                .expectOne((request) => request.url.endsWith('default-models/'))
                .flush('boom', { status: 500, statusText: 'Server Error' });
        } else if (orgDefault !== 'loading') {
            answerDefaultModels({ cdt_llm_config: orgDefault });
        }
        fixture.detectChanges();
        return fixture.nativeElement;
    }

    const trigger = (root: HTMLElement): HTMLElement =>
        root.querySelector<HTMLElement>('.default-llm-field app-llm-model-selector .selected-model')!;
    const overlay = (): HTMLElement => TestBed.inject(OverlayContainer).getContainerElement();

    function openSelect(root: HTMLElement): void {
        trigger(root).click();
        fixture.detectChanges();
    }

    function pick(root: HTMLElement, choice: 'Triage model' | 'Use Default' | 'Clear'): void {
        openSelect(root);
        const target =
            choice === 'Triage model'
                ? Array.from(overlay().querySelectorAll<HTMLElement>('.model-item')).find((item) =>
                      item.textContent?.includes(choice)
                  )
                : Array.from(overlay().querySelectorAll<HTMLElement>('button')).find((button) =>
                      button.textContent?.trim().startsWith(choice)
                  );
        target!.click();
        fixture.detectChanges();
    }

    it.each([
        {
            choice: 'Triage model' as const,
            from: { default_llm_config: null, use_default_llm_config: true },
            saved: { default_llm_config: TRIAGE_MODEL, use_default_llm_config: false },
        },
        {
            choice: 'Use Default' as const,
            from: { default_llm_config: TRIAGE_MODEL, use_default_llm_config: false },
            saved: { default_llm_config: null, use_default_llm_config: true },
        },
        {
            choice: 'Clear' as const,
            from: { default_llm_config: null, use_default_llm_config: true },
            saved: { default_llm_config: null, use_default_llm_config: false },
        },
    ])('saves the table with the Default LLM picked: $choice', ({ choice, from, saved }) => {
        const root = open(from, ORG_DEFAULT);

        pick(root, choice);

        expect(fixture.componentInstance.onSaveSilently()?.data.table).toMatchObject(saved);
    });

    it("shows a table on the default by the organization's default model", () => {
        const root = open({ default_llm_config: null, use_default_llm_config: true }, ORG_DEFAULT);

        const shownNames = Array.from(trigger(root).querySelectorAll('.model-name, .custom-name'), (name) =>
            name.textContent?.trim()
        );
        expect(shownNames).toEqual(['Use Default', 'org-default-model · Org default model']);
    });

    it.each([
        { when: 'while the defaults are loading', orgDefault: 'loading' as const, disabled: false, hint: null },
        { when: 'after the defaults failed to load', orgDefault: 'failed' as const, disabled: false, hint: null },
        {
            when: 'once loaded while the organization has none',
            orgDefault: null,
            disabled: true,
            hint: 'No default Classification Decision Table LLM is set. Set one in Settings > AI Models.',
        },
    ])('offers "Use Default" disabled=$disabled, hint=$hint, $when', ({ orgDefault, disabled, hint }) => {
        const root = open({ default_llm_config: TRIAGE_MODEL, use_default_llm_config: false }, orgDefault);

        openSelect(root);

        const option = Array.from(overlay().querySelectorAll<HTMLButtonElement>('button')).find((button) =>
            button.textContent?.trim().startsWith('Use Default')
        )!;
        expect(option.textContent?.trim()).toBe('Use Default');
        expect(option.disabled).toBe(disabled);
        const hintId = option.getAttribute('aria-describedby');
        expect(hintId ? document.getElementById(hintId)?.textContent?.trim() : null).toBe(hint);
        expect(overlay().textContent?.includes('No default')).toBe(hint !== null);
    });

    it("hands the grid the organization's default once the Default LLM is switched to it, on the next table too", () => {
        const root = open({ default_llm_config: TRIAGE_MODEL, use_default_llm_config: false }, ORG_DEFAULT);
        const gridDefaultLlm = (): unknown =>
            (
                fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent
            ).defaultLlmId();
        expect(gridDefaultLlm()).toBe(TRIAGE_MODEL);

        pick(root, 'Use Default');
        expect(gridDefaultLlm()).toBe(ORG_DEFAULT);

        // The panel switches to another table: it follows that table's Default LLM control, not the first one's.
        const other = tableNode();
        fixture.componentRef.setInput('node', {
            ...other,
            id: 'table2',
            data: {
                ...other.data,
                table: { ...other.data.table, default_llm_config: TRIAGE_MODEL, use_default_llm_config: false },
            },
        } as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();
        expect(gridDefaultLlm()).toBe(TRIAGE_MODEL);

        pick(root, 'Use Default');
        expect(gridDefaultLlm()).toBe(ORG_DEFAULT);
    });

    it('names the select by its visible label', () => {
        const root = open({ default_llm_config: TRIAGE_MODEL, use_default_llm_config: false }, ORG_DEFAULT);

        const labelId = trigger(root).getAttribute('aria-labelledby')?.split(' ')[0];
        expect(document.getElementById(labelId!)?.textContent?.trim()).toBe('Default LLM (all prompts)');
    });
});

describe('ClassificationDecisionTableNodePanelComponent — explaining a rule of a table on the default model', () => {
    const ORG_DEFAULT = 9;
    const EXPLAINABLE_ROWS = [
        rule({ group_name: 'Approve', route_code: 'approve', expression: 'score > 0.8', order: 1 }),
        rule({ group_name: 'Reject', route_code: 'reject', expression: 'score < 0.2', order: 2 }),
    ];

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
    });

    function renderOverlay(): void {
        TestBed.inject(NgZone).run(() => TestBed.inject(ApplicationRef).tick());
    }

    it("asks for the explanation on the organization's default model, which the server does not resolve", () => {
        const explainApi = { explain: vi.fn(() => of({ explanations: [], failures: [] })) };
        configurePanelTestBed({ providers: [{ provide: CdtExplainApiService, useValue: explainApi }] });
        TestBed.overrideComponent(CdtDecisionTreeDialogComponent, {
            remove: { imports: [FFlowModule, FZoomDirective] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CdtDecisionTreeBlockComponent, {
            remove: { imports: [FFlowModule] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        const node = {
            ...tableNode(),
            data: {
                name: 'Triage',
                table: {
                    condition_groups: EXPLAINABLE_ROWS,
                    prompts: {},
                    default_llm_config: null,
                    use_default_llm_config: true,
                },
            },
            ports: generatePortsForClassificationDecisionTableNode(NODE_ID, EXPLAINABLE_ROWS),
        } as unknown as ClassificationDecisionTableNodeModel;
        TestBed.inject(FlowService).setFlow({ nodes: [node], connections: [] });
        const fixture = renderPanel(node);
        answerDefaultModels({ cdt_llm_config: ORG_DEFAULT });
        fixture.detectChanges();

        fixture.componentInstance.openDecisionTree();
        renderOverlay();
        const approveBlock = [...document.querySelectorAll<HTMLElement>('app-cdt-decision-tree-block')].find(
            (block) => block.querySelector('.cdt-tree-block__title')?.textContent?.trim() === 'Approve'
        )!;
        approveBlock.querySelector<HTMLElement>('.cdt-tree-block__body')!.click();
        renderOverlay();
        document.querySelector<HTMLButtonElement>('app-cdt-decision-tree-detail .cdt-tree-detail__explain')!.click();
        renderOverlay();

        expect(explainApi.explain).toHaveBeenCalledTimes(1);
        expect((explainApi.explain.mock.calls[0] as unknown[])[1]).toMatchObject({ llm_config: ORG_DEFAULT });
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the LLM Override select of a prompt', () => {
    const llmPrompt = {
        prompt_text: 'Classify',
        llm_config: null,
        output_schema: { type: 'object' },
        result_variable: 'result',
        variable_mappings: {},
    };
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    beforeEach(() => {
        configurePanelTestBed();
        // The JSON editor runs Monaco, which jsdom cannot.
        TestBed.overrideComponent(ClassificationDecisionTableNodePanelComponent, {
            remove: { imports: [JsonEditorComponent] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        const node = tableNode();
        const prompts = { 'My prompt': { ...llmPrompt }, 'Other prompt': { ...llmPrompt } };
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...node,
            data: { ...node.data, table: { ...node.data.table, prompts } },
        } as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();
        fixture.componentInstance.activeTab.set('prompts');
        fixture.detectChanges();
    });

    /** Opens the card of `promptId` and returns the ids its LLM Override select is labelled by. */
    function labelledByOfOpenedCard(promptId: string): string[] {
        const card = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.prompt-card')
        ).find((candidate) => candidate.querySelector('.prompt-id')?.textContent?.trim() === promptId)!;
        card.querySelector<HTMLElement>('.prompt-id')!.click();
        fixture.detectChanges();
        const trigger = card.querySelector<HTMLElement>('app-llm-model-selector .selected-model')!;
        return trigger.getAttribute('aria-labelledby')!.split(' ');
    }

    it('is named by its visible label even when the prompt name holds spaces', () => {
        const ids = labelledByOfOpenedCard('My prompt');

        expect(ids.every((id) => document.getElementById(id) !== null)).toBe(true);
        expect(document.getElementById(ids[0])?.textContent?.trim()).toBe('LLM Override');
    });

    it('gets a label of its own on each prompt', () => {
        const [firstLabelId] = labelledByOfOpenedCard('My prompt');
        const [secondLabelId] = labelledByOfOpenedCard('Other prompt');

        expect(document.getElementById(secondLabelId)?.textContent?.trim()).toBe('LLM Override');
        expect(secondLabelId).not.toBe(firstLabelId);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the fallback LLM', () => {
    function llmConfig(id: number, modelName: string): FullLLMConfig {
        return {
            id,
            custom_name: '',
            api_key_secret_id: 1,
            modelDetails: { name: modelName },
            providerDetails: null,
        } as FullLLMConfig;
    }

    const LLM_CONFIGS = [llmConfig(4, 'gpt-primary'), llmConfig(5, 'claude-backup')];

    function render({
        fallbackLlmConfig = null as number | null,
        isPreview = false,
        providers = [] as Provider[],
    } = {}): {
        fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
        field: HTMLElement;
    } {
        configurePanelTestBed({
            isPreview,
            providers: [
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal(LLM_CONFIGS), getFullLLMConfigs: () => of(LLM_CONFIGS) },
                },
                ...providers,
            ],
        });
        const node = tableNode();
        const fixture = renderPanel({
            ...node,
            data: { ...node.data, table: { ...node.data.table, fallback_llm_config: fallbackLlmConfig } },
        } as ClassificationDecisionTableNodeModel);
        // The header holds two model selects (Default and Fallback); this is the Fallback one's diff mark.
        const field = (fixture.nativeElement as HTMLElement)
            .querySelector('.fallback-llm-field')!
            .closest<HTMLElement>('app-diff-field-mark')!;
        return { fixture, field };
    }

    function sentFallback(fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>): unknown {
        return sentTableItem(fixture.componentInstance.onSaveSilently()!)['fallback_llm_config'];
    }

    it('saves the fallback LLM picked in the selector, and none after Clear', () => {
        const { fixture, field } = render({ fallbackLlmConfig: 4 });
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        const openSelector = (): void => {
            field.querySelector<HTMLButtonElement>('button.selected-model')!.click();
            fixture.detectChanges();
        };

        openSelector();
        Array.from(overlay.querySelectorAll<HTMLButtonElement>('app-llm-model-item button'))
            .find((option) => option.textContent?.includes('claude-backup'))!
            .click();
        fixture.detectChanges();
        expect(sentFallback(fixture)).toBe(5);

        openSelector();
        overlay.querySelector<HTMLButtonElement>('.dropdown-footer button')!.click();
        fixture.detectChanges();
        expect(sentFallback(fixture)).toBeNull();
    });

    it('names a saved fallback LLM that is no longer listed by its id, not as none', () => {
        const { field } = render({ fallbackLlmConfig: 99 });

        const shown = field.querySelector('button.selected-model')!.textContent!;
        expect(shown).toContain('99');
        expect(shown).not.toContain('None');
    });

    it('shows the fallback LLM without a selector to open in a read-only editor', () => {
        const { field } = render({ fallbackLlmConfig: 4, isPreview: true });

        expect(field.querySelector('app-llm-model-selector button')).toBeNull();
        expect(field.querySelector('.selected-model.readonly')!.textContent).toContain('gpt-primary');
    });

    it('marks the fallback LLM on the Changes tab when a restore changes it', () => {
        const { field } = render({
            fallbackLlmConfig: 5,
            isPreview: true,
            providers: [
                provideChangesTabDiff({
                    fields: [
                        {
                            path: 'fallback_llm_config',
                            field: 'fallback_llm_config',
                            status: 'changed',
                            current: 4,
                            version: 5,
                        },
                    ],
                }),
            ],
        });

        expect(field.classList).toContain('diff-field-mark--shown');
    });
});

describe('ClassificationDecisionTableNodePanelComponent — model configurations in the recycle bin', () => {
    function renderLinkedTable(): {
        fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
        node: ClassificationDecisionTableNodeModel;
    } {
        configurePanelTestBed();
        const binned = TestBed.inject(BinnedModelConfigsService);
        binned.add('llm', [
            { id: 4, name: 'Old chat' },
            { id: 5, name: 'Old backup' },
        ]);
        binned.add('decision', [{ id: 9, name: 'Old judge' }]);
        const prompt = { prompt_text: '', output_schema: null, result_variable: 'spam', variable_mappings: {} };
        const node = tableNode();
        const linked = {
            ...node,
            data: {
                ...node.data,
                table: {
                    ...node.data.table,
                    default_llm_config: 4,
                    fallback_llm_config: 5,
                    prompts: {
                        ask: { ...prompt, llm_config: 4 },
                        judge: { ...prompt, kind: 'decision', llm_config: null, decision_config: 9 },
                        live: { ...prompt, llm_config: 6 },
                    },
                },
            },
        } as ClassificationDecisionTableNodeModel;
        return { fixture: renderPanel(linked), node: linked };
    }

    it('sends every link to them unchanged when the table is saved, also after the node moved on the canvas', () => {
        const { fixture, node } = renderLinkedTable();
        fixture.componentRef.setInput('node', { ...node, position: { x: 50, y: 50 } });
        fixture.detectChanges();

        const sent = sentTableItem(fixture.componentInstance.onSaveSilently()!);

        expect(sent).toMatchObject({ default_llm_config: 4, use_default_llm_config: false, fallback_llm_config: 5 });
        expect(sent['prompt_configs']).toEqual([
            expect.objectContaining({ prompt_key: 'ask', llm_config: 4 }),
            expect.objectContaining({ prompt_key: 'judge', decision_config: 9 }),
            expect.objectContaining({ prompt_key: 'live', llm_config: 6 }),
        ]);
    });

    // A save clears them on a table that undo brought back; the open panel must not put them back.
    it('drops the links a save cleared on the canvas, keeping the live one and the unsaved edits', () => {
        const { fixture, node } = renderLinkedTable();
        const nameInput = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            '[formControlName="node_name"] input, input[formControlName="node_name"]'
        )!;
        nameInput.value = 'Triage renamed';
        nameInput.dispatchEvent(new Event('input'));
        fixture.componentInstance.updatePrompt('ask', 'prompt_text', 'Is it spam?');
        fixture.detectChanges();

        const table = structuredClone(node.data.table);
        table.default_llm_config = null;
        table.fallback_llm_config = null;
        table.prompts!['ask'].llm_config = null;
        table.prompts!['judge'].decision_config = null;
        fixture.componentRef.setInput('node', { ...node, data: { ...node.data, table } });
        fixture.detectChanges();

        const sent = sentTableItem(fixture.componentInstance.onSaveSilently()!);
        expect(sent).toMatchObject({
            node_name: 'Triage renamed',
            default_llm_config: null,
            use_default_llm_config: false,
            fallback_llm_config: null,
        });
        expect(sent['prompt_configs']).toEqual([
            expect.objectContaining({ prompt_key: 'ask', llm_config: null, prompt_text: 'Is it spam?' }),
            expect.objectContaining({ prompt_key: 'judge', decision_config: null }),
            expect.objectContaining({ prompt_key: 'live', llm_config: 6 }),
        ]);
    });
});
