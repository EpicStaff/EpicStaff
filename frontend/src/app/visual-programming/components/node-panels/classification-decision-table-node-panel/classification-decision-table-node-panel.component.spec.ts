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
import { FullLLMConfig, FullLLMConfigService } from '@shared/services';
import { SECRET_CODE_NEEDS_USE_MESSAGE } from '@shared/utils';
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
import { NodeSaveErrorsStore } from '../../../services/node-save-errors.store';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { UndoRedoService } from '../../../services/undo-redo.service';
import { createFlowConnection } from '../../../utils/connection.factory';
import { FieldChange, FieldName, NodeDiffStatus } from '../../../utils/diff';
import { buildUuidToBackendIdMap, getConnectionDiff, getNodeDiff } from '../../../utils/save/diff';
import { buildBulkSavePayload } from '../../../utils/save/payload';
import {
    codeMarkDescriptions,
    renderCodeDiffViewWithStubEditor,
    shownCodeDiffs,
} from '../../code-diff-view/code-diff-view.testing';
import { provideChangesTabDiff } from '../../missing-reference-note/missing-reference-note.testing';
import { StorageGrantsFieldComponent } from '../shared/storage-grants-field/storage-grants-field.component';
import { CDT_ROUTE_CONTINUE_COPY } from './cdt.constants';
import { CdtDecisionTreeBlockComponent } from './cdt-decision-tree-dialog/cdt-decision-tree-block/cdt-decision-tree-block.component';
import { CdtDecisionTreeDialogComponent } from './cdt-decision-tree-dialog/cdt-decision-tree-dialog.component';
import {
    CdtEnableContinueRequest,
    CdtRuleIdentityEdit,
    ClassificationDecisionTableGridComponent,
} from './classification-decision-table-grid/classification-decision-table-grid.component';
import { ClassificationDecisionTableNodePanelComponent } from './classification-decision-table-node-panel.component';

/**
 * The panel half of "Enable Continue": free the route port on the canvas, then
 * adopt the grid's rows. Mounted with the panel's real template and a stand-in for
 * the grid alone (the real one has its own DOM spec): renaming or dropping one of the
 * template's grid bindings fails here. Unknown bindings are errors, not warnings.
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
            voice_llm_config: null,
            transcription_llm_config: null,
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

describe('ClassificationDecisionTableNodePanelComponent — enabling Continue on a wired route code', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
    let panel: ClassificationDecisionTableNodePanelComponent;
    let flowService: FlowService;
    let undoRedo: UndoRedoService;
    let toastError: ReturnType<typeof vi.spyOn>;

    function create(isPreview = false): void {
        configurePanelTestBed({ isPreview });

        flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [tableNode(), pythonNode('py1'), pythonNode('py2')],
            connections: [APPROVE_CONNECTION, UNRELATED_CONNECTION],
        });
        undoRedo = TestBed.inject(UndoRedoService);
        toastError = vi.spyOn(TestBed.inject(ToastService), 'error').mockImplementation(() => undefined);

        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.detectChanges();
        panel = fixture.componentInstance;
        panel.conditionGroups.set(CANVAS_ROWS.map((row) => ({ ...row })));
    }

    function grid(): GridStubComponent {
        return fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;
    }

    /** The wired route ports the panel hands the grid. */
    function portIds(): ReadonlySet<string> {
        fixture.detectChanges();
        return grid().routePortIdsWithTarget();
    }

    /** The rows the panel hands the grid. */
    function rowsHandedToGrid(): ConditionGroup[] {
        fixture.detectChanges();
        return grid().conditionGroups();
    }

    /** What the grid emits once the user confirms Continue. */
    function confirmInGrid(request: CdtEnableContinueRequest): void {
        grid().enableContinueRequest.emit(request);
        fixture.detectChanges();
    }

    /** What the shell does: it feeds the panel the live node from `FlowService`. */
    function feedLiveNode(): void {
        fixture.componentRef.setInput(
            'node',
            flowService.nodes().find((node) => node.id === NODE_ID)
        );
    }

    function connectionIds(): string[] {
        return flowService.connections().map((connection) => connection.id);
    }

    it('removes the connection on the port, with an undo snapshot first, then adopts the rows', () => {
        create();
        const order: string[] = [];
        const stateChanged = vi.spyOn(undoRedo, 'stateChanged').mockImplementation(() => order.push('snapshot'));
        const deleteSelections = vi.spyOn(flowService, 'deleteSelections');
        deleteSelections.mockImplementationOnce((selection) => {
            order.push('delete');
            return FlowService.prototype.deleteSelections.call(flowService, selection);
        });

        confirmInGrid({ portId: APPROVE_PORT, rows: confirmedRows() });

        expect(order).toEqual(['snapshot', 'delete']);
        expect(stateChanged).toHaveBeenCalledTimes(1);
        expect(deleteSelections).toHaveBeenCalledExactlyOnceWith({
            fNodeIds: [],
            fConnectionIds: [APPROVE_CONNECTION.id],
        });
        expect(connectionIds()).toEqual([UNRELATED_CONNECTION.id]);
        expect(rowsHandedToGrid()).toEqual(confirmedRows());
        expect(toastError).not.toHaveBeenCalled();
    });

    it('adopts the rows without a snapshot when the port is already free', () => {
        create();
        const stateChanged = vi.spyOn(undoRedo, 'stateChanged');
        const otherPort = `${NODE_ID}_decision-route-reject`;

        confirmInGrid({ portId: otherPort, rows: confirmedRows() });

        expect(stateChanged).not.toHaveBeenCalled();
        expect(connectionIds()).toEqual([APPROVE_CONNECTION.id, UNRELATED_CONNECTION.id]);
        expect(rowsHandedToGrid()).toEqual(confirmedRows());
    });

    it('says so and keeps the rows unticked when the connection survives', () => {
        create();
        vi.spyOn(flowService, 'deleteSelections').mockImplementation(() => undefined);

        confirmInGrid({ portId: APPROVE_PORT, rows: confirmedRows() });

        expect(toastError).toHaveBeenCalledExactlyOnceWith(
            CDT_ROUTE_CONTINUE_COPY.enableContinueFailed,
            undefined,
            'bottom-right'
        );
        expect(rowsHandedToGrid()[0].continue_flag).toBe(false);
    });

    it('does nothing in a read-only editor', () => {
        create(true);
        const deleteSelections = vi.spyOn(flowService, 'deleteSelections');

        confirmInGrid({ portId: APPROVE_PORT, rows: confirmedRows() });

        expect(deleteSelections).not.toHaveBeenCalled();
        expect(connectionIds()).toContain(APPROVE_CONNECTION.id);
        expect(rowsHandedToGrid()[0].continue_flag).toBe(false);
    });

    describe('wired route ports handed to the grid', () => {
        it('lists a route code wired on the canvas', () => {
            create();

            expect([...portIds()]).toEqual([APPROVE_PORT]);
        });

        it('keeps the same set — so the grid does not refresh — while the answer is unchanged', () => {
            create();
            const before = portIds();

            flowService.removeConnection(UNRELATED_CONNECTION.id);
            feedLiveNode();

            expect(portIds()).toBe(before);
        });

        it('hands over a new set once the route is unwired', () => {
            create();
            const before = portIds();

            flowService.deleteSelections({ fNodeIds: [], fConnectionIds: [APPROVE_CONNECTION.id] });
            feedLiveNode();

            expect(portIds()).not.toBe(before);
            expect(portIds().size).toBe(0);
        });
    });
});

/**
 * Explanations follow a rule whose route code changes: the grid reports the edit,
 * the panel has the store move them, and the shell's autosave pushes the edited
 * rows without putting the old keys back. The decision tree is the real dialog,
 * opened by the panel through the CDK the way the button opens it; Foblex is
 * stripped from it as in its own spec.
 */
describe('ClassificationDecisionTableNodePanelComponent — explanations of a rule whose route code changes', () => {
    const MODEL = 7;
    const OLD_KEY = 'rule:route:approve:decision';
    const NEW_KEY = 'rule:route:approved:decision';
    const EXPLAINED: CdtExplanation = { text: 'Approves confident scores', fingerprint: 'f', generatedBy: 'model' };

    const EXPLAINABLE_ROWS = [
        rule({ group_name: 'Approve', route_code: 'approve', expression: 'score > 0.8', order: 1 }),
        rule({ group_name: 'Reject', route_code: 'reject', expression: 'score < 0.2', order: 2 }),
    ];

    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
    let panel: ClassificationDecisionTableNodePanelComponent;
    let flowService: FlowService;
    let explainApi: { explain: ReturnType<typeof vi.fn> };
    let persistRequests: string[];

    beforeAll(() => {
        // The detail window measures its code block with a ResizeObserver; jsdom has none.
        const scope = globalThis as unknown as { ResizeObserver?: unknown };
        scope.ResizeObserver ??= class {
            observe(): void {}
            unobserve(): void {}
            disconnect(): void {}
        };
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        document.querySelectorAll('.cdk-overlay-container').forEach((element) => (element.innerHTML = ''));
        localStorage.clear();
    });

    function create(
        explanations: CdtExplanations,
        isPreview = false,
        defaultLlm: Partial<ClassificationDecisionTableData> = { default_llm_config: MODEL }
    ): void {
        localStorage.clear();
        explainApi = { explain: vi.fn() };
        configurePanelTestBed({ isPreview, providers: [{ provide: CdtExplainApiService, useValue: explainApi }] });
        TestBed.overrideComponent(CdtDecisionTreeDialogComponent, {
            remove: { imports: [FFlowModule, FZoomDirective] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CdtDecisionTreeBlockComponent, {
            remove: { imports: [FFlowModule] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });

        flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...tableNode(),
                    data: {
                        name: 'Triage',
                        table: { condition_groups: EXPLAINABLE_ROWS, prompts: {}, ...defaultLlm },
                    },
                    ports: generatePortsForClassificationDecisionTableNode(NODE_ID, EXPLAINABLE_ROWS),
                    explanations,
                } as unknown as ClassificationDecisionTableNodeModel,
            ],
            connections: [],
        });
        persistRequests = [];
        TestBed.inject(SidePanelService).cdtExplanationsSaveRequest$.subscribe((nodeId) =>
            persistRequests.push(nodeId)
        );

        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        feedLiveNode();
        fixture.detectChanges();
        panel = fixture.componentInstance;
    }

    function grid(): GridStubComponent {
        return fixture.debugElement.query(By.directive(GridStubComponent)).componentInstance as GridStubComponent;
    }

    /** What the shell does once change detection reaches it: feeds the panel the live node. */
    function feedLiveNode(): void {
        fixture.componentRef.setInput(
            'node',
            flowService.nodes().find((node) => node.id === NODE_ID)
        );
    }

    function canvasExplanations(): CdtExplanations {
        const node = flowService.nodes().find((candidate) => candidate.id === NODE_ID);
        return (node as ClassificationDecisionTableNodeModel).explanations ?? {};
    }

    /** What the grid emits for a typed route code: the edit, then the rows. */
    function editRouteCodeInGrid(rowIndex: number, routeCode: string): void {
        const rowsBefore = panel.conditionGroups();
        const rowsAfter = rowsBefore.map((row, index) =>
            index === rowIndex ? { ...row, route_code: routeCode } : { ...row }
        );
        grid().ruleIdentityEdit.emit({ rowsBefore, rowsAfter, rowIndex });
        grid().conditionGroupsChange.emit(rowsAfter);
    }

    /**
     * The shell's autosave: it runs in the change detection pass that will hand the
     * panel the updated canvas node, but before it does — so the panel still holds the
     * node from before the move. Then pushed to the canvas as `onNodePanelAutosaved` does.
     */
    function autosaveAsTheShellDoes(): ClassificationDecisionTableNodeModel {
        const pushed = panel.onSave();
        if (!pushed) throw new Error('the panel saved nothing');
        flowService.updateNode(pushed);
        feedLiveNode();
        fixture.detectChanges();
        return pushed;
    }

    // -- the decision tree, in the CDK overlay ---------------------------------

    function renderOverlay(): void {
        TestBed.inject(NgZone).run(() => TestBed.inject(ApplicationRef).tick());
    }

    function openTree(): void {
        panel.openDecisionTree();
        renderOverlay();
    }

    function closeTree(): void {
        TestBed.inject(Dialog).closeAll();
        renderOverlay();
    }

    function treeBlock(title: string): HTMLElement {
        const block = [...document.querySelectorAll<HTMLElement>('app-cdt-decision-tree-block')].find(
            (candidate) => candidate.querySelector('.cdt-tree-block__title')?.textContent?.trim() === title
        );
        if (!block) throw new Error(`no block titled ${title}`);
        return block;
    }

    function openTreeBlock(title: string): void {
        treeBlock(title).querySelector<HTMLElement>('.cdt-tree-block__body')!.click();
        renderOverlay();
    }

    function treeDetail(): HTMLElement {
        const detail = document.querySelector<HTMLElement>('app-cdt-decision-tree-detail');
        if (!detail) throw new Error('no detail window');
        return detail;
    }

    it('moves the explanations to the new key on the canvas node, and asks for no persist', () => {
        create({ [OLD_KEY]: EXPLAINED });

        editRouteCodeInGrid(0, 'approved');

        expect(canvasExplanations()).toEqual({ [NEW_KEY]: EXPLAINED });
        expect(persistRequests).toEqual([]);
    });

    it('keeps the moved explanations in the autosave that runs before the canvas node reaches the panel', () => {
        create({ [OLD_KEY]: EXPLAINED });

        editRouteCodeInGrid(0, 'approved');
        const pushed = autosaveAsTheShellDoes();

        expect(pushed.explanations).toEqual({ [NEW_KEY]: EXPLAINED });
        expect(pushed.data.table.condition_groups[0].route_code).toBe('approved');
        expect(canvasExplanations()).toEqual({ [NEW_KEY]: EXPLAINED });
        // Saved with what it pushed, so the panel reads clean once the node arrives.
        expect(panel.isDirty()).toBe(false);
    });

    it("asks for an explanation on the organization's default model while the table follows it", () => {
        const ORG_DEFAULT = 9;
        create({}, false, { default_llm_config: null, use_default_llm_config: true });
        answerDefaultModels({ cdt_llm_config: ORG_DEFAULT });
        explainApi.explain.mockReturnValue(of({ explanations: [], failures: [] }));

        openTree();
        openTreeBlock('Approve');
        treeDetail().querySelector<HTMLButtonElement>('.cdt-tree-detail__explain')!.click();
        renderOverlay();

        expect(explainApi.explain).toHaveBeenCalledTimes(1);
        expect(explainApi.explain.mock.calls[0][1]).toMatchObject({ llm_config: ORG_DEFAULT });
    });

    it('moves nothing in a read-only editor', () => {
        create({ [OLD_KEY]: EXPLAINED }, true);

        editRouteCodeInGrid(0, 'approved');

        expect(canvasExplanations()).toEqual({ [OLD_KEY]: EXPLAINED });
    });

    it('shows a generated explanation as outdated in the decision tree after the route code changes', () => {
        create({});
        explainApi.explain.mockReturnValue(
            of({
                explanations: [{ id: 'row-0:decision', text: 'Approves confident scores', generated_by: 'model' }],
                failures: [],
            })
        );

        openTree();
        openTreeBlock('Approve');
        treeDetail().querySelector<HTMLButtonElement>('.cdt-tree-detail__explain')!.click();
        renderOverlay();
        expect(Object.keys(canvasExplanations())).toEqual([OLD_KEY]);
        expect(treeBlock('Approve').querySelector('.cdt-tree-block__outdated')).toBeNull();
        closeTree();

        editRouteCodeInGrid(0, 'approved');
        autosaveAsTheShellDoes();
        // On the node, which is what a save sends — the cache alone would show it
        // in this browser and lose it everywhere else.
        expect(Object.keys(canvasExplanations())).toEqual([NEW_KEY]);

        openTree();
        expect(treeBlock('Approve').querySelector('.cdt-tree-block__outdated')).not.toBeNull();
        expect(treeBlock('Reject').querySelector('.cdt-tree-block__outdated')).toBeNull();
        openTreeBlock('Approve');
        expect(treeDetail().querySelector('.cdt-tree-detail__explanation')?.textContent?.trim()).toBe(
            'Approves confident scores'
        );
        expect(treeDetail().querySelector('.cdt-tree-detail__outdated')).not.toBeNull();
        // Only the generation asked for a persist; the move rides with the table edit.
        expect(persistRequests).toEqual([NODE_ID]);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — execution timeouts of the pre- and post-computation', () => {
    let panel: ClassificationDecisionTableNodePanelComponent;

    /** The panel's two timeout fields. */
    interface TimeoutPanel {
        preExecutionTimeout: ExecutionTimeoutFormField;
        postExecutionTimeout: ExecutionTimeoutFormField;
    }

    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    function open(
        preSeconds: number | undefined,
        postSeconds: number | undefined,
        preCode = 'def main(): pass',
        isPreview = false
    ): void {
        configurePanelTestBed({ isPreview });
        const node = tableNode();
        const timedNode = {
            ...node,
            data: {
                ...node.data,
                table: {
                    ...node.data.table,
                    pre_computation: { code: preCode, execution_timeout: preSeconds },
                    post_computation: { code: 'def main(): pass', execution_timeout: postSeconds },
                },
            },
        } as ClassificationDecisionTableNodeModel;
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({ nodes: [timedNode], connections: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());

        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.detectChanges();
        panel = fixture.componentInstance;
    }

    function showsTimeoutOnTab(tab: 'precomputation' | 'postcomputation'): boolean {
        panel.activeTab.set(tab);
        fixture.detectChanges();
        return fixture.debugElement.query(By.directive(ExecutionTimeoutFieldComponent)) !== null;
    }

    function fields(): TimeoutPanel {
        return panel as unknown as TimeoutPanel;
    }

    it('shows each stored timeout, and the default for a code without one', () => {
        open(90, undefined);

        expect(fields().preExecutionTimeout.control.value).toBe(90);
        expect(fields().postExecutionTimeout.control.value).toBe(TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds);
    });

    it('puts each edited timeout on its own code, and keeps none on a code whose timeout was not edited', () => {
        open(undefined, undefined);

        fields().preExecutionTimeout.edit(300);
        const table = panel.onSaveSilently()?.data.table;

        expect(table?.pre_computation?.execution_timeout).toBe(300);
        expect(table?.post_computation?.execution_timeout).toBeUndefined();

        fields().postExecutionTimeout.edit(45);
        expect(panel.onSaveSilently()?.data.table.post_computation?.execution_timeout).toBe(45);
    });

    /**
     * Picks `label` in the panel's Export menu. The menu sits in the header template the side-panel shell renders,
     * so this hands the item to the handler that template binds.
     */
    function exportFrom(label: string): void {
        const item = panel.exportFormatItems.find((menuItem) => menuItem.label === label);
        panel.onExportItemSelected(item!);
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
        open(90, undefined);

        exportFrom(label);

        expect(cdtExportJobRequests()).toEqual([{ ids: [21], export_format: exportFormat }]);
    });

    it.each(['CSV', 'JSON'])(
        'does not export to %s while the flow has unsaved changes, and says to save first',
        (label) => {
            open(90, undefined);
            const toastWarning = vi.spyOn(TestBed.inject(ToastService), 'warning').mockImplementation(() => undefined);
            const flowService = TestBed.inject(FlowService);
            flowService.updateNode({ ...flowService.nodes()[0], node_name: 'Renamed after the last save' });

            exportFrom(label);

            expect(toastWarning).toHaveBeenCalledTimes(1);
            expect(toastWarning.mock.calls[0][0]).toBe('Save the flow before exporting');
            expect(cdtExportJobRequests()).toEqual([]);
        }
    );

    /** Types into the timeout input of `tab`, as the user does, and stays in it: no blur, no Enter. */
    function typeTimeout(tab: 'precomputation' | 'postcomputation', text: string): void {
        panel.activeTab.set(tab);
        fixture.detectChanges();
        const input = fixture.debugElement.query(By.css('app-execution-timeout-field input'))
            .nativeElement as HTMLInputElement;
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    it('saves timeouts still being typed when the panel closes before the input blurs (Esc, switching nodes)', () => {
        open(undefined, undefined);

        typeTimeout('precomputation', '00:05:00');
        typeTimeout('postcomputation', '00:00:45');

        expect(panel.isDirty()).toBe(true);
        const table = panel.onSave()?.data.table;
        expect(table?.pre_computation?.execution_timeout).toBe(300);
        expect(table?.post_computation?.execution_timeout).toBe(45);
    });

    it('names each timeout by its block, so screen readers tell the two apart', () => {
        open(90, 90);

        const groupLabel = (tab: 'precomputation' | 'postcomputation'): string | null => {
            panel.activeTab.set(tab);
            fixture.detectChanges();
            return (fixture.nativeElement as HTMLElement)
                .querySelector('app-execution-timeout-field [role="group"]')!
                .getAttribute('aria-label');
        };

        expect(groupLabel('precomputation')).toBe('Pre-computation code timeout');
        expect(groupLabel('postcomputation')).toBe('Post-computation code timeout');
    });

    /** The pre-computation code the bulk save sends for `node`, a new node of the flow. */
    function sentPreComputation(node: NodeModel): Record<string, unknown> | null {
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
        const [item] = payload['classification_decision_table_node_list'] as Record<string, unknown>[];
        return item['pre_python_code'] as Record<string, unknown> | null;
    }

    it('shows and enables the timeout of every block, with or without code', () => {
        open(90, undefined, '  ');

        expect(showsTimeoutOnTab('precomputation')).toBe(true);
        expect(showsTimeoutOnTab('postcomputation')).toBe(true);
        expect(fields().preExecutionTimeout.control.enabled).toBe(true);
        expect(fields().postExecutionTimeout.control.enabled).toBe(true);
    });

    it('checks the timeout of a block without code like any other visible field', () => {
        open(undefined, undefined, '  ');

        fields().preExecutionTimeout.edit(TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds - 1);

        expect(panel.form.invalid).toBe(true);
        expect(panel.onSaveSilently()).toBeNull();
    });

    it('still checks the timeout once the code of its block is cleared', () => {
        open(90, undefined);
        fields().preExecutionTimeout.edit(TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds - 1);

        panel.onPreCodeChange('');

        expect(showsTimeoutOnTab('precomputation')).toBe(true);
        expect(panel.onSaveSilently()).toBeNull();
    });

    it('keeps the timeout typed into a block without code, and sends it only once the block has code', () => {
        open(undefined, undefined, '  ');
        fields().preExecutionTimeout.edit(300);

        const withoutCode = panel.onSaveSilently()!;
        expect(withoutCode.data.table.pre_computation?.execution_timeout).toBe(300);
        expect(sentPreComputation(withoutCode)).toBeNull();

        panel.onPreCodeChange('x = 1');

        const withCode = panel.onSaveSilently()!;
        expect(withCode.data.table.pre_computation?.execution_timeout).toBe(300);
        expect(sentPreComputation(withCode)?.['execution_timeout']).toBe(300);
    });

    it('disables both timeouts on a read-only flow', () => {
        open(90, undefined, '  ', true);

        expect(fields().preExecutionTimeout.control.disabled).toBe(true);
        expect(fields().postExecutionTimeout.control.disabled).toBe(true);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — storage grant lock per slot', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    /**
     * A user holding exactly these Files actions (and everything outside Files). The backend holds the node with its
     * grants unless `neverSaved`; `canvasPreGrants` are the pre-code boxes on the canvas when they differ from it.
     */
    function open(
        files: ActionCode[],
        options: { neverSaved?: boolean; canvasPreGrants?: { read: boolean; write: boolean; delete: boolean } } = {}
    ): void {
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
            // Pre-code runs with Write; post-code with Read only.
            preStorageGrants: { read: false, write: true, delete: false },
            postStorageGrants: { read: true, write: false, delete: false },
        };
        const canvasNode = options.canvasPreGrants ? { ...node, preStorageGrants: options.canvasPreGrants } : node;
        TestBed.inject(FlowService).setFlow({ nodes: [canvasNode], connections: [] });
        TestBed.inject(SavedFlowStateService).setSavedFlow({
            nodes: options.neverSaved ? [] : [node],
            connections: [],
        });
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', canvasNode);
        fixture.detectChanges();
    }

    function showTab(tab: 'precomputation' | 'postcomputation'): void {
        fixture.componentInstance.setActiveTab(tab);
        fixture.detectChanges();
    }

    function banner(): string | null {
        const element = (fixture.nativeElement as HTMLElement).querySelector('app-hint-message');
        return element ? (element.textContent ?? '').trim() : null;
    }

    function editorReadOnly(): boolean {
        return fixture.debugElement.query(By.directive(CodeEditorStubComponent)).componentInstance.readOnly();
    }

    function storageBoxesReadOnly(): boolean {
        return fixture.debugElement.query(By.directive(StorageGrantsFieldComponent)).componentInstance.readonly();
    }

    it('locks the pre-code slot code editor but leaves its storage boxes shown and editable when the user lacks Write', () => {
        open([ActionCode.Read]);
        showTab('precomputation');

        expect(banner()).toContain("Files: Create, Files: Update, which you don't have");
        expect(editorReadOnly()).toBe(true);
        expect(storageBoxesReadOnly()).toBe(false);
    });

    it('leaves the post-code slot editable when only the pre-code slot exceeds the permissions', () => {
        open([ActionCode.Read]);
        showTab('postcomputation');

        expect(banner()).toBeNull();
        expect(editorReadOnly()).toBe(false);
        expect(storageBoxesReadOnly()).toBe(false);
    });

    it('locks neither slot for a user who holds every permission', () => {
        open([ActionCode.Read, ActionCode.Create, ActionCode.Update, ActionCode.Delete]);
        showTab('precomputation');

        expect(banner()).toBeNull();
        expect(editorReadOnly()).toBe(false);
        expect(storageBoxesReadOnly()).toBe(false);
    });

    it('keeps the pre-code slot locked, asking to save first, while the canvas boxes are unticked but not saved', () => {
        open([ActionCode.Read], { canvasPreGrants: { read: false, write: false, delete: false } });
        showTab('precomputation');

        expect(banner()).toContain('Save your file access changes first');
        expect(editorReadOnly()).toBe(true);
        expect(storageBoxesReadOnly()).toBe(false);
    });

    it('locks no slot of a node that was never saved', () => {
        open([ActionCode.Read], { neverSaved: true });
        showTab('precomputation');

        expect(banner()).toBeNull();
        expect(editorReadOnly()).toBe(false);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the pre- and post-computation on the Changes tab of a version preview', () => {
    type ComputationTab = 'precomputation' | 'postcomputation';

    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    const changeOf = (field: FieldName, current: unknown, version: unknown): FieldChange => ({
        path: field,
        field,
        status: 'changed',
        current,
        version,
    });
    const CODE_CHANGES: Record<ComputationTab, FieldChange> = {
        precomputation: changeOf('pre_computation.code', 'pre = 1\n', 'pre = 2\n'),
        postcomputation: changeOf('post_computation.code', 'post = 1\n', 'post = 2\n'),
    };

    /** The panel on `tab`, widened unless `expanded` is false; with no diff off the Changes tab. */
    function open(
        tab: ComputationTab | 'table',
        diff: { status: NodeDiffStatus; fields: FieldChange[] } | null,
        expanded = true
    ): HTMLElement {
        configurePanelTestBed({ isPreview: true, providers: diff ? [provideChangesTabDiff(diff)] : [] });
        renderCodeDiffViewWithStubEditor();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({ nodes: [tableNode()], connections: [] });
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.componentRef.setInput('isExpanded', expanded);
        fixture.detectChanges();
        // The panel opens on the Decision Table tab.
        if (tab !== 'table') {
            const label = tab === 'precomputation' ? 'Pre-computation' : 'Post-computation';
            Array.from(fixture.nativeElement.querySelectorAll('.tab-link') as NodeListOf<HTMLElement>)
                .find((link) => link.textContent!.trim().startsWith(label))!
                .click();
            fixture.detectChanges();
        }
        return fixture.nativeElement;
    }

    const codeEditors = (root: HTMLElement): number => root.querySelectorAll('app-code-editor').length;

    it.each(['precomputation', 'postcomputation'] as const)(
        'shows the changed code of the %s tab as a diff of the current canvas code and the version code, widened',
        (tab) => {
            const root = open(tab, { status: 'changed', fields: Object.values(CODE_CHANGES) });

            expect(shownCodeDiffs(fixture.debugElement)).toEqual([
                { current: CODE_CHANGES[tab].current, version: CODE_CHANGES[tab].version },
            ]);
            expect(codeEditors(root)).toBe(0);
            expect(codeMarkDescriptions(root)).toEqual([]);
        }
    );

    it.each(['precomputation', 'postcomputation'] as const)(
        'marks the code column of the %s tab in the minimized panel, with the expand hint',
        (tab) => {
            const root = open(tab, { status: 'changed', fields: Object.values(CODE_CHANGES) }, false);

            expect(codeMarkDescriptions(root)).toEqual(['Expand the panel to see the changes.']);
            expect(codeEditors(root)).toBe(1);
            expect(shownCodeDiffs(fixture.debugElement)).toEqual([]);
        }
    );

    const KEEPS_EDITOR = [
        {
            case: 'only the other code changed',
            diff: { status: 'changed' as const, fields: [CODE_CHANGES.postcomputation] },
        },
        { case: 'the node is added', diff: { status: 'added' as const, fields: [CODE_CHANGES.precomputation] } },
        { case: 'the node is removed', diff: { status: 'deleted' as const, fields: [CODE_CHANGES.precomputation] } },
        { case: 'off the Changes tab (Preview tab, live editor)', diff: null },
    ].flatMap((keeps) => [true, false].map((expanded) => ({ ...keeps, expanded })));

    it.each(KEEPS_EDITOR)(
        'keeps the normal pre-computation editor when $case (widened: $expanded)',
        ({ diff, expanded }) => {
            const root = open('precomputation', diff, expanded);

            expect(codeEditors(root)).toBe(1);
            expect(codeMarkDescriptions(root)).toEqual([]);
            expect(shownCodeDiffs(fixture.debugElement)).toEqual([]);
        }
    );

    /** The tab links with a "changed" dot, each by its accessible name. */
    const flaggedTabs = (root: HTMLElement): string[] =>
        Array.from(root.querySelectorAll<HTMLElement>('.tab-link'))
            .filter((link) => link.querySelector('.tab-link__changed-dot') !== null)
            .map((link) => link.textContent!.replace(/\s+/g, ' ').trim());

    it.each([
        {
            changed: changeOf('pre_computation.code', 'a', 'b'),
            flagged: ['Pre-computation (restore changes this tab)'],
        },
        {
            changed: changeOf('pre_computation.execution_timeout', 90, 120),
            flagged: ['Pre-computation (restore changes this tab)'],
        },
        {
            changed: changeOf('post_computation.code', 'a', 'b'),
            flagged: ['Post-computation (restore changes this tab)'],
        },
        {
            changed: {
                ...changeOf('prompts[].result_variable', 'a', 'b'),
                path: 'prompts[key=triage].result_variable',
            },
            flagged: ['Prompt library (restore changes this tab)'],
        },
        { changed: changeOf('node_name', 'Triage', 'Sort'), flagged: [] },
    ])('flags the tab of a changed $changed.field, on any tab', ({ changed, flagged }) => {
        expect(flaggedTabs(open('table', { status: 'changed', fields: [changed] }))).toEqual(flagged);
    });

    /** The current canvas value each shown field mark describes, as a screen reader hears it. */
    const markDescriptions = (root: HTMLElement): string[] =>
        Array.from(root.querySelectorAll('.diff-field-mark--shown')).map(
            (mark) => document.getElementById(mark.getAttribute('aria-describedby') ?? '')?.textContent ?? ''
        );

    it.each([
        {
            tab: 'precomputation' as const,
            change: changeOf('pre_computation.output_variable_path', 'pre.out', null),
            description: 'Current canvas: pre.out',
        },
        {
            tab: 'precomputation' as const,
            change: changeOf('pre_computation.secret_names', ['API_KEY'], []),
            description: 'Current canvas: API_KEY',
        },
        {
            tab: 'postcomputation' as const,
            change: changeOf('post_computation.execution_timeout', 30, 120),
            description: 'Current canvas: 00:00:30',
        },
    ])('marks the changed $change.field on its tab, with the current canvas value', ({ tab, change, description }) => {
        const root = open(tab, { status: 'changed', fields: [change] }, false);

        expect(markDescriptions(root)).toEqual([description]);
    });

    it.each([
        { case: 'on an added node', diff: { status: 'added' as const, fields: [CODE_CHANGES.precomputation] } },
        { case: 'off the Changes tab', diff: null },
    ])('flags no tab $case', ({ diff }) => {
        expect(flaggedTabs(open('table', diff))).toEqual([]);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the prompts and the default LLM on the Changes tab of a version preview', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    const TRIAGE_PROMPT = {
        prompt_text: 'Sort the ticket',
        llm_config: 3,
        output_schema: { type: 'object' },
        result_variable: 'category',
        variable_mappings: { ticket: 'variables.ticket' },
    };

    const promptChange = (field: string, current: unknown, version: unknown): FieldChange => ({
        path: `prompts[key=triage].${field}`,
        field: `prompts[].${field}` as FieldName,
        status: 'changed',
        current,
        version,
    });
    const VERSION_MODEL = 7;
    const ORG_DEFAULT = 6;
    const UNNAMED_ORG_DEFAULT = 8;
    const LLM_CONFIGS = [
        { id: VERSION_MODEL, custom_name: 'Version model', modelDetails: { name: 'gpt-4o' } },
        { id: ORG_DEFAULT, custom_name: 'Org default model', modelDetails: { name: 'claude-sonnet' } },
        { id: UNNAMED_ORG_DEFAULT, custom_name: '', modelDetails: { name: 'llama-3' } },
    ] as FullLLMConfig[];

    const defaultLlmChange: FieldChange = {
        path: 'default_llm_config',
        field: 'default_llm_config',
        status: 'changed',
        current: 5,
        version: 7,
    };

    /** The version table with the prompt "triage" and default LLM 7 (or `defaultLlm`), on the Prompt library tab. */
    function open(
        diff: { status: NodeDiffStatus; fields: FieldChange[] } | null,
        defaultLlm: Partial<ClassificationDecisionTableData> = { default_llm_config: 7 }
    ): HTMLElement {
        configurePanelTestBed({
            isPreview: true,
            providers: [
                ...(diff ? [provideChangesTabDiff(diff)] : []),
                {
                    provide: FullLLMConfigService,
                    useValue: { fullLLMConfigs: signal(LLM_CONFIGS), getFullLLMConfigs: () => of(LLM_CONFIGS) },
                },
            ],
        });
        renderCodeDiffViewWithStubEditor();
        // The JSON editor runs Monaco, which jsdom cannot.
        TestBed.overrideComponent(ClassificationDecisionTableNodePanelComponent, {
            remove: { imports: [JsonEditorComponent] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        const node = tableNode();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [
                {
                    ...node,
                    data: {
                        ...node.data,
                        table: { ...node.data.table, prompts: { triage: TRIAGE_PROMPT }, ...defaultLlm },
                    },
                } as NodeModel,
            ],
            connections: [],
        });
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.detectChanges();
        Array.from(fixture.nativeElement.querySelectorAll('.tab-link') as NodeListOf<HTMLElement>)
            .find((link) => link.textContent!.trim().startsWith('Prompt library'))!
            .click();
        fixture.detectChanges();
        return fixture.nativeElement;
    }

    const descriptionOf = (element: Element | null): string =>
        document.getElementById(element?.getAttribute('aria-describedby') ?? '')?.textContent ?? '';
    const card = (root: HTMLElement, promptId: string): HTMLElement =>
        Array.from(root.querySelectorAll<HTMLElement>('.prompt-card')).find(
            (candidate) => candidate.querySelector('.prompt-id')?.textContent?.trim() === promptId
        )!;
    const openCard = (root: HTMLElement): void => {
        card(root, 'triage').querySelector<HTMLElement>('.prompt-card-header')!.click();
        fixture.detectChanges();
    };

    it('marks a changed prompt card with the fields a restore changes, those without a field of their own too', () => {
        const root = open({
            status: 'changed',
            fields: [
                promptChange('prompt_text', 'Sort it', 'Sort the ticket'),
                promptChange('variable_mappings', {}, TRIAGE_PROMPT.variable_mappings),
            ],
        });

        const header = card(root, 'triage').querySelector('.prompt-card-header');
        expect(header?.classList).toContain('diff-field-mark--shown');
        expect(descriptionOf(header)).toBe(
            'Restore changes this field. Changed fields: Prompt text, Variable mappings.'
        );
    });

    it('lists a kind change and the System One fields a restore changes in the card tooltip', () => {
        const root = open({
            status: 'changed',
            fields: [
                promptChange('kind', 'system_one', 'llm'),
                promptChange('prompt_text', '', 'Sort the ticket'),
                promptChange('system_one_config', 4, null),
                promptChange('input_map', { text: 'variables.text' }, {}),
                promptChange('questions', { correct: { type: 'noul', instructions: 'Right?', criteria: {} } }, {}),
            ],
        });

        expect(descriptionOf(card(root, 'triage').querySelector('.prompt-card-header'))).toBe(
            'Restore changes this field. Changed fields: Kind, Prompt text, System One configuration, Input to classify, Questions.'
        );
    });

    it('tags a System One entry a restore removes as the other System One cards are', () => {
        const root = open({
            status: 'changed',
            fields: [
                {
                    path: 'prompts[key=Company check]',
                    field: 'prompts[]',
                    status: 'deleted',
                    current: { kind: 'system_one', result_variable: 'checked' },
                    version: null,
                },
            ],
        });

        const removed = card(root, 'Company check');
        expect(removed.classList).toContain('prompt-card--removed');
        expect(removed.querySelector('.prompt-kind-tag')?.textContent?.trim()).toBe('S1');
    });

    it.each(['Enter', ' '])(
        'opens and closes a marked card from the keyboard (%j), as its header is focusable',
        (key) => {
            const root = open({ status: 'changed', fields: [promptChange('result_variable', 'kind', 'category')] });
            const header = card(root, 'triage').querySelector<HTMLElement>('.prompt-card-header')!;
            const press = (): KeyboardEvent => {
                const event = new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true });
                header.dispatchEvent(event);
                fixture.detectChanges();
                return event;
            };

            expect(header.getAttribute('tabindex')).toBe('0');
            const opening = press();
            expect(card(root, 'triage').querySelector('.prompt-card-body')).not.toBeNull();
            expect(opening.defaultPrevented).toBe(key === ' ');
            press();
            expect(card(root, 'triage').querySelector('.prompt-card-body')).toBeNull();
        }
    );

    it.each(['Enter', ' '])(
        'leaves a key (%j) on the prompt-id button of a marked header to the button, which clicks the header itself',
        (key) => {
            const root = open({ status: 'changed', fields: [promptChange('result_variable', 'kind', 'category')] });
            const idButton = card(root, 'triage').querySelector<HTMLButtonElement>('.prompt-card-header .prompt-id')!;

            idButton.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true }));
            fixture.detectChanges();
            expect(card(root, 'triage').querySelector('.prompt-card-body')).toBeNull();

            idButton.click();
            fixture.detectChanges();
            expect(card(root, 'triage').querySelector('.prompt-card-body')).not.toBeNull();
        }
    );

    it('marks a prompt a restore adds, and shows a canvas prompt it removes as a read-only struck card', () => {
        const root = open({
            status: 'changed',
            fields: [
                {
                    path: 'prompts[key=triage]',
                    field: 'prompts[]',
                    status: 'added',
                    current: null,
                    version: TRIAGE_PROMPT,
                },
                {
                    path: 'prompts[key=legacy]',
                    field: 'prompts[]',
                    status: 'deleted',
                    current: { ...TRIAGE_PROMPT, result_variable: 'old_category' },
                    version: null,
                },
            ],
        });

        // The status is heard, not hovered: a card-wide tooltip would cover the tooltips of the controls inside.
        const added = card(root, 'triage');
        expect(added.classList).toContain('prompt-card--added');
        expect(added.querySelector(':scope > .visually-hidden')?.textContent).toBe('Restore adds this prompt: ');
        expect(added.hasAttribute('title')).toBe(false);
        const removed = card(root, 'legacy');
        expect(removed.classList).toContain('prompt-card--removed');
        expect(removed.querySelector(':scope > .visually-hidden')?.textContent).toBe('Restore removes this prompt: ');
        expect(removed.hasAttribute('title')).toBe(false);
        expect(removed.textContent).toContain('old_category');
        expect(removed.querySelector('button')).toBeNull();
    });

    it('marks each changed field of an opened card, an LLM by its name or number', () => {
        const root = open({
            status: 'changed',
            fields: [promptChange('llm_config', 5, 3), promptChange('result_variable', 'kind', 'category')],
        });
        openCard(root);

        const fieldMarks = Array.from(
            card(root, 'triage').querySelectorAll('.prompt-card-body .diff-field-mark--shown')
        );
        expect(fieldMarks.map(descriptionOf)).toEqual(['Current canvas: LLM #5', 'Current canvas: kind']);
    });

    it('shows a changed output schema as a JSON diff in the side editor', () => {
        const root = open({
            status: 'changed',
            fields: [promptChange('output_schema', { type: 'string' }, TRIAGE_PROMPT.output_schema)],
        });
        openCard(root);
        fixture.componentInstance.openSideEditor('triage', 'schema');
        fixture.detectChanges();

        expect(shownCodeDiffs(fixture.debugElement)).toEqual([
            { current: '{\n  "type": "string"\n}', version: '{\n  "type": "object"\n}' },
        ]);
    });

    /** The Default LLM select's mark, its field label inside it. */
    const defaultLlmMark = (root: HTMLElement): HTMLElement =>
        Array.from(root.querySelectorAll<HTMLElement>('app-diff-field-mark')).find((mark) =>
            mark.querySelector('.default-llm-field')
        )!;

    it.each([
        {
            case: 'a version on the default, the canvas on a config',
            version: { default_llm_config: null, use_default_llm_config: true },
            change: { current: VERSION_MODEL, version: 'use-default' },
            orgDefault: ORG_DEFAULT,
            shown: 'Use Default claude-sonnet (Org default model)',
            description: 'Current canvas: Version model',
        },
        {
            case: 'a version on a config, the canvas on the default',
            version: { default_llm_config: VERSION_MODEL, use_default_llm_config: false },
            change: { current: 'use-default', version: VERSION_MODEL },
            orgDefault: ORG_DEFAULT,
            shown: 'gpt-4o (Version model)',
            description: 'Current canvas: Use Default · claude-sonnet (Org default model)',
        },
        {
            case: 'the canvas on a default config without a name',
            version: { default_llm_config: VERSION_MODEL, use_default_llm_config: false },
            change: { current: 'use-default', version: VERSION_MODEL },
            orgDefault: UNNAMED_ORG_DEFAULT,
            shown: 'gpt-4o (Version model)',
            description: 'Current canvas: Use Default · llama-3',
        },
    ])(
        'marks the Default LLM select a restore changes: $case',
        ({ version, change, orgDefault, shown, description }) => {
            const root = open({ status: 'changed', fields: [{ ...defaultLlmChange, ...change }] }, version);
            answerDefaultModels({ cdt_llm_config: orgDefault });
            fixture.detectChanges();

            const mark = defaultLlmMark(root);
            expect(mark.classList).toContain('diff-field-mark--shown');
            const shownNames = Array.from(
                mark.querySelectorAll('.selected-model .model-name, .selected-model .custom-name'),
                (name) => name.textContent?.trim()
            );
            expect(shownNames.join(' ')).toBe(shown);
            expect(descriptionOf(mark)).toBe(description);
        }
    );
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
        expect(shownNames).toEqual(['Use Default', 'org-default-model (Org default model)']);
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

describe('ClassificationDecisionTableNodePanelComponent — code that reads secrets', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    /** Only the pre-computation code reads a secret. */
    function open(canUseSecrets: boolean): void {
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
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', {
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
        fixture.detectChanges();
    }

    function showTab(tab: 'precomputation' | 'postcomputation'): void {
        fixture.componentInstance.activeTab.set(tab);
        fixture.detectChanges();
    }

    function codeEditorReadOnly(): boolean {
        return (
            fixture.debugElement.query(By.directive(CodeEditorStubComponent))
                .componentInstance as CodeEditorStubComponent
        ).readOnly();
    }

    function showsLockHint(): boolean {
        return (fixture.nativeElement as HTMLElement).textContent?.includes(SECRET_CODE_NEEDS_USE_MESSAGE) ?? false;
    }

    it('locks only the block whose code reads secrets without Secrets:Use', () => {
        open(false);

        showTab('precomputation');
        expect([codeEditorReadOnly(), showsLockHint()]).toEqual([true, true]);

        showTab('postcomputation');
        expect([codeEditorReadOnly(), showsLockHint()]).toEqual([false, false]);
    });

    it('leaves both blocks editable with Secrets:Use', () => {
        open(true);

        showTab('precomputation');
        expect([codeEditorReadOnly(), showsLockHint()]).toEqual([false, false]);
    });

    it('locks the storage boxes in a version preview', () => {
        configurePanelTestBed({ isPreview: true });
        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', tableNode());
        fixture.detectChanges();

        showTab('postcomputation');
        const boxes = fixture.debugElement.query(By.directive(StorageGrantsFieldComponent));
        expect(boxes.componentInstance.readonly()).toBe(true);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — stored code fields', () => {
    it('saves the stored entrypoint and global kwargs of each block, which it does not edit', () => {
        configurePanelTestBed();
        const node = tableNode();
        const stored = { code: 'def run(): pass', entrypoint: 'run', global_kwargs: { retries: 3 } };
        const fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...node,
            data: { ...node.data, table: { ...node.data.table, pre_computation: stored, post_computation: stored } },
        } as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();

        const { pre_computation, post_computation } = fixture.componentInstance.createUpdatedNode().data.table;

        expect([pre_computation?.entrypoint, pre_computation?.global_kwargs]).toEqual(['run', { retries: 3 }]);
        expect([post_computation?.entrypoint, post_computation?.global_kwargs]).toEqual(['run', { retries: 3 }]);
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the pre-computation Input List on save', () => {
    it('saves the filled and the named rows as they are, and leaves out a row added and left empty', () => {
        configurePanelTestBed();
        const node = tableNode();
        const fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...node,
            data: {
                ...node.data,
                table: {
                    ...node.data.table,
                    pre_computation: { code: 'def main(): pass', input_map: { text: 'variables.text', topic: '' } },
                },
            },
        } as ClassificationDecisionTableNodeModel);
        fixture.detectChanges();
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

describe('ClassificationDecisionTableNodePanelComponent — System One entries in the Prompt Library', () => {
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;
    let panel: ClassificationDecisionTableNodePanelComponent;

    function open(prompts: ClassificationDecisionTableNodeModel['data']['table']['prompts'] = {}): void {
        configurePanelTestBed();
        const node = tableNode();
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [{ ...node, data: { ...node.data, table: { ...node.data.table, prompts } } }],
            connections: [],
        });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());

        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.detectChanges();
        panel = fixture.componentInstance;
        panel.activeTab.set('prompts');
        fixture.detectChanges();
    }

    function headerButton(label: string): HTMLButtonElement {
        const button = [
            ...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>(
                '.prompt-section-header button'
            ),
        ].find((candidate) => candidate.textContent?.trim() === label);
        if (!button) throw new Error(`no header button ${label}`);
        return button;
    }

    function click(button: HTMLElement): void {
        button.click();
        fixture.detectChanges();
    }

    function sentPromptConfigs(): Record<string, unknown>[] {
        const node = panel.onSaveSilently()!;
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
        const [item] = payload['classification_decision_table_node_list'] as Record<string, unknown>[];
        return item['prompt_configs'] as Record<string, unknown>[];
    }

    it('offers both kinds of entry, with the LLM button keeping its behaviour', () => {
        open();

        // Not through `click()`: it would render the LLM card, whose JSON editor needs Monaco.
        headerButton('LLM prompt').click();

        expect(Object.keys(panel.prompts())).toEqual(['prompt_1']);
        expect(panel.prompts()['prompt_1'].kind).toBeUndefined();
    });

    const SYSTEM_ONE_ENTRY = {
        prompt_text: '',
        llm_config: null,
        output_schema: null,
        variable_mappings: {},
        kind: 'system_one' as const,
    };

    it('adds a System One entry with the empty System One shape, named System One', () => {
        open();

        click(headerButton('System One'));

        expect(panel.prompts()['System One']).toEqual({
            kind: 'system_one',
            system_one_config: null,
            questions: {},
            input_map: {},
            prompt_text: '',
            llm_config: null,
            output_schema: null,
            result_variable: 'system_one_1',
            variable_mappings: {},
        });
        expect(panel.editingPromptId()).toBe('System One');
    });

    it('names a further entry after the first free number and keeps its result variable an identifier', () => {
        open({
            'System One': { ...SYSTEM_ONE_ENTRY, result_variable: 'system_one_1' },
            'System One 3': { ...SYSTEM_ONE_ENTRY, result_variable: 'system_one_2' },
        });

        click(headerButton('System One'));

        expect(Object.keys(panel.prompts())).toEqual(['System One', 'System One 3', 'System One 2']);
        expect(panel.prompts()['System One 2'].result_variable).toBe('system_one_3');
    });

    it('does not reuse a result variable that another entry already holds', () => {
        open({ checker: { ...SYSTEM_ONE_ENTRY, result_variable: 'system_one_1' } });

        click(headerButton('System One'));

        expect(panel.prompts()['System One'].result_variable).toBe('system_one_2');
    });

    it('puts the Name field beside the System One config and keeps it renamable', () => {
        open();
        click(headerButton('System One'));
        const nameInput = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>(
            'app-cdt-system-one-entry .prompt-name--paired .field-input'
        )!;

        nameInput.value = 'Fit check';
        nameInput.dispatchEvent(new Event('input', { bubbles: true }));
        nameInput.dispatchEvent(new Event('blur'));

        expect(Object.keys(panel.prompts())).toEqual(['Fit check']);
    });

    it('sends the new System One entry as a System One entry, with no config and no questions yet', () => {
        open();

        click(headerButton('System One'));

        expect(sentPromptConfigs()).toEqual([
            expect.objectContaining({
                prompt_key: 'System One',
                kind: 'system_one',
                system_one_config: null,
                questions: {},
                input_map: {},
                llm_config: null,
            }),
        ]);
    });

    it('shows the new entry as a System One card with its own body instead of the LLM fields', () => {
        open();

        click(headerButton('System One'));
        const card = (fixture.nativeElement as HTMLElement).querySelector('.prompt-card')!;

        expect(card.querySelector('.prompt-kind-tag')?.textContent?.trim()).toBe('S1');
        expect(card.querySelector('app-cdt-system-one-entry')).not.toBeNull();
        expect(card.textContent).not.toContain('LLM Override');
    });

    it('stores what the System One card emits on the entry', () => {
        open();
        click(headerButton('System One'));

        panel.updatePromptFields('System One', { system_one_config: 7 });

        expect(sentPromptConfigs()[0]).toMatchObject({ system_one_config: 7 });
    });
});

describe('ClassificationDecisionTableNodePanelComponent — the delete prompt message', () => {
    it('shows a prompt name with markup as text, because the dialog renders the message as HTML', () => {
        const confirm = vi.fn<(options: { message: string }) => Observable<boolean>>(() => of(false));
        configurePanelTestBed({ providers: [{ provide: ConfirmationDialogService, useValue: { confirm } }] });
        const fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', tableNode());
        fixture.detectChanges();

        fixture.componentInstance.deletePrompt('<img src=https://example.com/x.gif>');

        const { message } = confirm.mock.calls[0][0];
        expect(message).toContain('<strong>&lt;img src=https://example.com/x.gif&gt;</strong>');
        expect(message).not.toContain('<img');
    });
});

describe('ClassificationDecisionTableNodePanelComponent — a prompt text the last save refused', () => {
    const SENT = 'Pull {context._x}';
    const REFUSED = "Placeholder '{context._x}' is not allowed.";
    let fixture: ComponentFixture<ClassificationDecisionTableNodePanelComponent>;

    const llmPrompt = (prompt_text: string) => ({
        prompt_text,
        llm_config: null,
        output_schema: { type: 'object' },
        result_variable: 'result',
        variable_mappings: {},
    });

    /** Two prompts sending the same text; the save refused it in `extract` only. */
    beforeEach(() => {
        configurePanelTestBed();
        // The JSON editor runs Monaco, which jsdom cannot.
        TestBed.overrideComponent(ClassificationDecisionTableNodePanelComponent, {
            remove: { imports: [JsonEditorComponent] },
            add: { schemas: [NO_ERRORS_SCHEMA] },
        });
        const node = tableNode();
        const prompts = { classify: llmPrompt(SENT), extract: llmPrompt(SENT) };
        const flowService = TestBed.inject(FlowService);
        flowService.setFlow({
            nodes: [{ ...node, data: { ...node.data, table: { ...node.data.table, prompts } } }],
            connections: [],
        });
        TestBed.inject(SavedFlowStateService).setSavedFlow(flowService.getFlowState());
        TestBed.inject(NodeSaveErrorsStore).setAll(
            new Map([
                [
                    NODE_ID,
                    [
                        {
                            field: 'prompt_text',
                            child: { list: 'prompt_configs', key: 'extract', position: 1 },
                            sentValue: SENT,
                            messages: [REFUSED],
                        },
                    ],
                ],
            ])
        );

        fixture = TestBed.createComponent(ClassificationDecisionTableNodePanelComponent);
        fixture.componentRef.setInput('node', flowService.nodes()[0]);
        fixture.detectChanges();
        fixture.componentInstance.activeTab.set('prompts');
        fixture.detectChanges();
    });

    function card(promptId: string): HTMLElement {
        return Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('.prompt-card')).find(
            (candidate) => candidate.querySelector('.prompt-id')?.textContent?.trim() === promptId
        )!;
    }

    function openCard(promptId: string): void {
        card(promptId).querySelector<HTMLElement>('.prompt-id')!.click();
        fixture.detectChanges();
    }

    function shownUnder(promptId: string): string[] {
        return Array.from(card(promptId).querySelectorAll('app-node-save-errors li')).map(
            (item) => item.textContent?.trim() ?? ''
        );
    }

    it('shows it under its own prompt only, and hides it once the text is edited', () => {
        openCard('classify');
        expect(shownUnder('classify')).toEqual([]);

        openCard('extract');
        expect(shownUnder('extract')).toEqual([REFUSED]);

        const promptText = card('extract').querySelector<HTMLTextAreaElement>('textarea[aria-label="Prompt"]')!;
        promptText.value = 'Pull {topic}';
        promptText.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(shownUnder('extract')).toEqual([]);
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
