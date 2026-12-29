import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, input, NO_ERRORS_SCHEMA, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FormArray, ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { ConfirmationDialogService, ExecutionTimeoutFormField } from '@shared/components';
import { NodeType, ResourceCode } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { Observable, of, Subject } from 'rxjs';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { GraphSessionService } from '../../../../features/flows/services/flows-sessions.service';
import { Venv, VenvStatus } from '../../../../features/virtual-environments/models/venv.model';
import { VenvsApiService } from '../../../../features/virtual-environments/services/venvs-api.service';
import { RunSessionSSEService } from '../../../../pages/running-graph/services/graph-session-sse.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { typeIntoExecutionTimeout } from '../../../../shared/components/execution-timeout-field/execution-timeout-field.testing';
import { RuffDiagnosticsService } from '../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../shared/ruff-linter/services/ruff-wasm.service';
import {
    provideLoadedExecutionTimeoutLimits,
    TEST_EXECUTION_TIMEOUT_LIMITS,
} from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { PythonNodeModel } from '../../../core/models/node.model';
import { PythonNode } from '../../../core/models/python-node.model';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { PollEvent, PythonCodeRunService } from '../../../services/python-code-run.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { mapPythonNodeToModel } from '../../../utils/load/nodes/python-node.mapper';
import { InputMapComponent } from '../../input-map/input-map.component';
import { NodeSecretsFieldComponent } from '../../node-secrets-field/node-secrets-field.component';
import { provideFlowFiles, toggleFlowFile } from '../shared/node-flow-files-field/node-flow-files-field.testing';
import {
    NODE_SAVING_MESSAGE,
    SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE,
    SAVE_NODE_BEFORE_CODE_RUN_MESSAGE,
    SAVE_TO_RUN_LATEST_CODE_MESSAGE,
    STORED_GRAPH_OUTDATED_MESSAGE,
} from '../shared/python-code-test-run/stored-python-code';
import { PythonNodePanelComponent } from './python-node-panel.component';

const pythonNode = {
    id: 'python-1',
    backendId: null,
    type: NodeType.PYTHON,
    node_name: 'Python #1',
    data: {
        code: 'def main(): pass',
        entrypoint: 'main',
        secret_ids: [7],
        secret_names: ['STRIPE_KEY'],
    },
    test_input: {},
    position: { x: 0, y: 0 },
    ports: null,
    size: { width: 200, height: 100 },
    input_map: {},
    output_variable_path: null,
} as unknown as PythonNodeModel;

// A user with Secrets:Use who may edit flows: any read-only here comes from the preview.
function create(isPreview: boolean): PythonNodePanelComponent {
    TestBed.configureTestingModule({
        providers: [
            provideLoadedExecutionTimeoutLimits(),
            { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
            { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
        ],
    });
    TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
    const fixture = TestBed.createComponent(PythonNodePanelComponent);
    fixture.componentRef.setInput('node', pythonNode);
    fixture.detectChanges();
    return fixture.componentInstance;
}

describe('PythonNodePanelComponent secrets', () => {
    it.each([
        { editor: 'a version preview', isPreview: true, editable: false },
        { editor: 'the live editor', isPreview: false, editable: true },
    ])('lets a user with Secrets:Use edit the secrets in $editor: $editable', ({ isPreview, editable }) => {
        expect(create(isPreview).canEditSecrets()).toBe(editable);
    });
});

/** The Python node as the backend stores it. */
const STORED_NODE: PythonNode = {
    id: 31,
    uuid: '00000000-0000-4000-8000-000000000031',
    node_number: 1,
    node_name: 'Python #1',
    graph: 1,
    python_code: { id: 5, code: 'def main(count): return count', entrypoint: 'main' },
    input_map: {},
    test_input: { count: '3' },
    output_variable_path: null,
    metadata: {},
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** Stands in for the venv picker, a form control the panel renders without its forms module here. */
@Component({ selector: 'app-select', template: '' })
class VenvSelectStubComponent {
    readonly readonly = input(false);
}

/** Stands in for the Input List: what the panel tells it (`nodeName` would otherwise land on the read-only DOM property). */
@Component({ selector: 'app-input-map', template: '' })
class InputMapStubComponent {
    readonly nodeName = input<string>();
    readonly runTestBlocker = input<string | null>(null);
}

/** Stands in for the execution timeout field: the field the panel hands it. */
@Component({ selector: 'app-execution-timeout-field', template: '' })
class ExecutionTimeoutFieldStubComponent {
    readonly field = input<ExecutionTimeoutFormField>();
}

describe('PythonNodePanelComponent test run', () => {
    let runService: { runPythonCode: ReturnType<typeof vi.fn>; pollResultWithEvents: ReturnType<typeof vi.fn> };
    let fixture: ComponentFixture<PythonNodePanelComponent>;
    let panel: PythonNodePanelComponent;

    beforeEach(() => {
        runService = {
            runPythonCode: vi.fn(() => new Subject<{ execution_id: string }>()),
            pollResultWithEvents: vi.fn(() => new Subject<PollEvent>()),
        };
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                provideLoadedExecutionTimeoutLimits(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canEditSecrets: () => true, isActivePermissionsLoaded: () => true },
                },
                { provide: PythonCodeRunService, useValue: runService },
                { provide: VenvsApiService, useValue: { getVenvs: () => of([]) } },
            ],
        });
        // The real template; the Input List and the timeout field are stubs that show what the panel hands them.
        TestBed.overrideComponent(PythonNodePanelComponent, {
            set: {
                imports: [InputMapStubComponent, ExecutionTimeoutFieldStubComponent, VenvSelectStubComponent],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        bindStoredGraph(STORED_NODE);
    });

    /** What the flows page binds: its graph as the backend last returned it. */
    function bindStoredGraph(...pythonNodes: PythonNode[]): void {
        TestBed.inject(FlowService).bindSavedGraph(signal({ python_node_list: pythonNodes } as unknown as GraphDto));
    }

    function open(node: PythonNodeModel = mapPythonNodeToModel(STORED_NODE)): void {
        fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        panel = fixture.componentInstance;
    }

    /** Why the Input List's Run cannot run now, as the panel tells it. */
    function blocker(): string | null {
        fixture.detectChanges();
        return fixture.debugElement.query(By.directive(InputMapStubComponent)).componentInstance.runTestBlocker();
    }

    it('saves the stored entrypoint and global kwargs it does not edit, with the edited timeout', () => {
        open(
            mapPythonNodeToModel({
                ...STORED_NODE,
                python_code: { ...STORED_NODE.python_code, entrypoint: 'run', global_kwargs: { retries: 3 } },
            })
        );

        fixture.debugElement
            .query(By.directive(ExecutionTimeoutFieldStubComponent))
            .componentInstance.field()
            .edit(300);
        const saved = panel.onSaveSilently()!.data;

        expect([saved.entrypoint, saved.global_kwargs, saved.execution_timeout]).toEqual(['run', { retries: 3 }, 300]);
    });

    it('runs the stored code of the node, by its backend id, with the parsed test values', () => {
        open();

        panel.onRunTest({ count: '3', name: 'Ada' });

        expect(runService.runPythonCode).toHaveBeenCalledWith({
            target: { type: 'python_node', id: STORED_NODE.id },
            variables: { count: 3, name: 'Ada' },
        });
    });

    it('is not blocked by an unsaved test value: the values are sent with the run', () => {
        open();

        (panel.form.get('test_input') as FormArray).at(0).patchValue({ value: '4' });

        expect(panel.testInputDirty()).toBe(true);
        expect(blocker()).toBeNull();
    });

    describe('after editing the code', () => {
        const EDITED_CODE = 'def main(count): return count + 1';
        const storedWithEditedCode: PythonNode = {
            ...STORED_NODE,
            python_code: { ...STORED_NODE.python_code, code: EDITED_CODE },
        };

        it('says the node is being saved while its save is in flight', () => {
            open();
            panel.onPythonCodeChange(EDITED_CODE);

            TestBed.inject(SidePanelService).markNodeSaving(panel.node().id);

            expect(blocker()).toBe(NODE_SAVING_MESSAGE);
        });

        it('runs once the stored node has the new code', () => {
            open();
            panel.onPythonCodeChange(EDITED_CODE);

            bindStoredGraph(storedWithEditedCode);
            panel.onRunTest({ count: '3' });

            expect(blocker()).toBeNull();
            expect(runService.runPythonCode).toHaveBeenCalledTimes(1);
        });

        it('offers Save when the panel is reopened with code that only reached the flow', () => {
            const autosaved = mapPythonNodeToModel(STORED_NODE);
            open({ ...autosaved, data: { ...autosaved.data, code: EDITED_CODE } });

            expect(panel.isDirty()).toBe(false);
            expect(panel.needsSave()).toBe(true);
            expect(blocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
        });
    });

    it('blocks the run after a code or secrets edit', () => {
        open();

        panel.onPythonCodeChange('def main(count): return count + 1');
        expect(blocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);

        panel.onPythonCodeChange(STORED_NODE.python_code.code);
        expect(blocker()).toBeNull();

        panel.onSecretsChange([7]);
        expect(blocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
    });

    it('asks to save a node without a backend id, offers Save for it, and does not run it', () => {
        open(pythonNode);

        panel.onRunTest({});

        expect(blocker()).toBe(SAVE_NODE_BEFORE_CODE_RUN_MESSAGE);
        expect(panel.needsSave()).toBe(true);
        expect(runService.runPythonCode).not.toHaveBeenCalled();
    });

    it('asks for a graph save for a node that is not in the stored graph (deleted, then restored)', () => {
        bindStoredGraph();
        open();

        expect(blocker()).toBe(SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE);
        expect(panel.needsSave()).toBe(false);
    });

    it('runs again after the Save round trip of a code edit', () => {
        open();
        const sidePanelService = TestBed.inject(SidePanelService);
        panel.onPythonCodeChange('def main(count): return count + 1');
        expect(panel.isDirty()).toBe(true);

        // What the flows page does for the shell's Save: mark it saving, take the saved graph, clear the mark.
        sidePanelService.markNodeSaving(panel.node().id);
        TestBed.tick();
        expect(blocker()).toBe(NODE_SAVING_MESSAGE);
        bindStoredGraph({
            ...STORED_NODE,
            python_code: { ...STORED_NODE.python_code, code: 'def main(count): return count + 1' },
        });
        sidePanelService.clearNodeSaving();
        TestBed.tick();

        expect(blocker()).toBeNull();
        expect(panel.needsSave()).toBe(false);
        expect(panel.isDirty()).toBe(false);
    });

    it('asks to refresh while the stored graph is outdated (another user saved it)', () => {
        TestBed.inject(FlowService).bindSavedGraph(signal(null));

        open();

        expect(blocker()).toBe(STORED_GRAPH_OUTDATED_MESSAGE);
    });

    describe('execution timeout', () => {
        const TIMED_NODE: PythonNode = {
            ...STORED_NODE,
            python_code: { ...STORED_NODE.python_code, execution_timeout: 90 },
        };

        function timeoutField(): ExecutionTimeoutFormField {
            return fixture.debugElement
                .query(By.directive(ExecutionTimeoutFieldStubComponent))
                .componentInstance.field();
        }

        function startRun(): void {
            const start$ = new Subject<{ execution_id: string }>();
            runService.runPythonCode.mockReturnValue(start$);
            panel.onRunTest({ count: '3' });
            start$.next({ execution_id: 'exec-1' });
        }

        it('saves the stored timeout of the code unchanged', () => {
            bindStoredGraph(TIMED_NODE);
            open(mapPythonNodeToModel(TIMED_NODE));

            expect(panel.onSaveSilently()?.data.execution_timeout).toBe(90);
        });

        it('saves no timeout on a code without one until it is edited', () => {
            open();

            expect(panel.onSaveSilently()?.data.execution_timeout).toBeUndefined();
        });

        it('saves a timeout still being typed when the panel closes before the input blurs (Esc, switching nodes)', () => {
            open();

            typeIntoExecutionTimeout(timeoutField(), '00:05:00');

            expect(panel.isDirty()).toBe(true);
            expect(panel.onSave()?.data.execution_timeout).toBe(300);
        });

        it('blocks the run after an unsaved timeout edit, until it is back to the stored one', () => {
            open();

            timeoutField().edit(300);
            expect(blocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);

            timeoutField().edit(TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds);
            expect(blocker()).toBeNull();
        });

        it.each([
            { case: 'its stored timeout', timeout: 90, waits: 90 },
            {
                case: 'the default the backend applies to code without one',
                timeout: undefined,
                waits: TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds,
            },
            {
                case: 'the maximum, without asking to save, for a stored timeout above it',
                timeout: 7200,
                waits: TEST_EXECUTION_TIMEOUT_LIMITS.maxSeconds,
            },
        ])('runs the stored code and waits for the result for $case', ({ timeout, waits }) => {
            const stored: PythonNode = {
                ...STORED_NODE,
                python_code: { ...STORED_NODE.python_code, execution_timeout: timeout },
            };
            bindStoredGraph(stored);
            open(mapPythonNodeToModel(stored));

            expect(blocker()).toBeNull();
            startRun();
            expect(runService.pollResultWithEvents).toHaveBeenCalledWith('exec-1', waits);
        });
    });
});

describe('PythonNodePanelComponent node name', () => {
    function openPanelBesideNodeNamed(otherNodeName: string): PythonNodePanelComponent {
        TestBed.configureTestingModule({
            providers: [
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
                provideLoadedExecutionTimeoutLimits(),
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
        const otherNode = { ...pythonNode, id: 'python-2', node_name: otherNodeName };
        TestBed.inject(FlowService).setFlow({
            nodes: [pythonNode, otherNode],
            connections: [],
            storageFilePermissions: [],
        });
        const fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', pythonNode);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    it.each([
        // The #N under the name tells same-named nodes apart.
        { case: 'the name another node in the flow has', name: 'Fetch orders', valid: true },
        { case: 'an empty name', name: '', valid: false },
        { case: 'a blank name', name: '   ', valid: false },
        { case: 'a name of 255 characters', name: 'x'.repeat(255), valid: true },
        { case: 'a name of 256 characters', name: 'x'.repeat(256), valid: false },
    ])('validates $case as valid=$valid', ({ name, valid }) => {
        const panel = openPanelBesideNodeNamed('Fetch orders');

        panel.form.controls['node_name'].setValue(name);

        expect(panel.form.controls['node_name'].valid).toBe(valid);
    });
});

describe('PythonNodePanelComponent Input List and main() signature', () => {
    let fixture: ComponentFixture<PythonNodePanelComponent>;
    let panel: PythonNodePanelComponent;

    afterEach(() => {
        fixture.destroy();
        vi.useRealTimers();
    });

    /** Opens a Python node with only its Input List rendered, as the user sees it. */
    function open(code: string, inputMap: Record<string, string>, isPreview = false, canUseSecrets = true): void {
        vi.useFakeTimers();
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: isPreview },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode) => resource !== ResourceCode.Secrets || canUseSecrets,
                        canEditSecrets: () => canUseSecrets,
                    },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { namesForIds: () => [], canUseSecret: () => canUseSecrets },
                },
                { provide: PythonCodeRunService, useValue: {} },
                { provide: GraphSessionService, useValue: {} },
                { provide: RunSessionSSEService, useValue: { status: signal(null) } },
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, {
            set: {
                template: `<form [formGroup]="form">
                    <app-input-map
                        [readonly]="isReadOnly()"
                        [showTestMode]="true"
                        [testMode]="isOpenTestMode()"
                        (testModeChange)="isOpenTestMode.set($event)"
                    />
                </form>`,
                imports: [ReactiveFormsModule, InputMapComponent],
            },
        });
        TestBed.overrideComponent(InputMapComponent, {
            set: { imports: [ReactiveFormsModule], schemas: [NO_ERRORS_SCHEMA] },
        });
        fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...pythonNode,
            data: { ...pythonNode.data, code },
            input_map: inputMap,
        } as PythonNodeModel);
        fixture.detectChanges();
        panel = fixture.componentInstance;
    }

    /** What the code editor emits once the user stopped typing for the debounce. */
    function editCode(code: string): void {
        panel.onPythonCodeChange(code);
        vi.advanceTimersByTime(300);
        fixture.detectChanges();
    }

    function rows(name: 'input_map' | 'test_input' = 'input_map'): { key: string; value: string }[] {
        return (panel.form.get(name) as FormArray).getRawValue() as { key: string; value: string }[];
    }

    function typeKey(rowIndex: number, text: string): void {
        const input = fixture.nativeElement.querySelectorAll('input[formControlName="key"]')[
            rowIndex
        ] as HTMLInputElement;
        input.value = text;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    function click(selector: string, index = 0): void {
        (fixture.nativeElement.querySelectorAll(selector)[index] as HTMLElement).click();
        fixture.detectChanges();
    }

    /** What the Test mode switch does; the panel is expanded, as Test mode asks the shell to. */
    function toggleTestMode(on: boolean): void {
        fixture.componentRef.setInput('isExpanded', true);
        fixture.debugElement.query(By.directive(InputMapComponent)).componentInstance.onTestModeToggle(on);
        fixture.detectChanges();
    }

    describe('when the code changes', () => {
        it('leaves a node whose list and signature disagree as it is when opened and echoed by the editor', () => {
            const code = 'def main(count: int = 1):\n    return count\n';
            open(code, { other: 'variables.other' });

            editCode(code);

            expect(panel.pythonCode).toBe(code);
            expect(rows()).toEqual([{ key: 'other', value: 'variables.other' }]);
            expect(panel.isDirty()).toBe(false);
        });

        it('shows a new node with the rows of its starting parameters once each, and stays clean', () => {
            const code = 'def main(payload, retries=3):\n    return payload\n';
            // The input map the node factory gives a new node starting with this code.
            open(code, { payload: 'variables.', retries: 'variables.' });

            editCode(code);

            expect(rows()).toEqual([
                { key: 'payload', value: 'variables.' },
                { key: 'retries', value: 'variables.' },
            ]);
            expect(panel.isDirty()).toBe(false);
        });

        it('follows the signature only once the typing stops: a rename keeps the path, a new name gets a row', () => {
            open('def main(count: int = 1, *args):\n    return count\n', { count: 'variables.count' });

            panel.onPythonCodeChange('def main(total: int = 1, name, *args):\n    return total\n');
            vi.advanceTimersByTime(299);
            expect(rows()).toEqual([{ key: 'count', value: 'variables.count' }]);

            vi.advanceTimersByTime(1);
            expect(rows()).toEqual([
                { key: 'total', value: 'variables.count' },
                { key: 'name', value: 'variables.' },
            ]);
            expect(panel.isDirty()).toBe(true);
        });

        it('keeps each path on its name when the parameters are reordered', () => {
            open('def main(a, b):\n    pass\n', { a: 'variables.a', b: 'variables.b' });

            editCode('def main(b, a):\n    pass\n');

            expect(rows()).toEqual([
                { key: 'a', value: 'variables.a' },
                { key: 'b', value: 'variables.b' },
            ]);
        });

        it('removes the row of a removed parameter and gives its path back when the name returns', () => {
            open('def main(count, name):\n    pass\n', { count: 'variables.count', name: 'variables.name' });

            editCode('def main(name):\n    pass\n');
            expect(rows()).toEqual([{ key: 'name', value: 'variables.name' }]);

            editCode('def main():\n    pass\n');
            editCode('def main(c):\n    pass\n');
            editCode('def main(count, c):\n    pass\n');
            expect(rows()).toEqual([
                { key: 'c', value: 'variables.' },
                { key: 'count', value: 'variables.count' },
            ]);
        });

        it('gives a path back to a new row renamed into a removed name', () => {
            open('def main(count):\n    pass\n', { count: 'variables.count' });

            editCode('def main():\n    pass\n');
            editCode('def main(co):\n    pass\n');
            editCode('def main(count):\n    pass\n');

            expect(rows()).toEqual([{ key: 'count', value: 'variables.count' }]);
        });

        it('only adds rows while **kwargs takes any row', () => {
            open('def main(**kwargs):\n    pass\n', { a: 'variables.a', b: 'variables.b' });

            editCode('def main(x, **kwargs):\n    pass\n');

            expect(rows()).toEqual([
                { key: 'a', value: 'variables.a' },
                { key: 'b', value: 'variables.b' },
                { key: 'x', value: 'variables.' },
            ]);
        });

        it('only adds rows for the first signature of a node opened without one', () => {
            open('# write main() here\n', { a: 'variables.a', b: 'variables.b' });

            editCode('def main(x):\n    pass\n');

            expect(rows().map((row) => row.key)).toEqual(['a', 'b', 'x']);
        });

        it.each([
            ['does not parse', 'def main(count, total: dict = {'],
            ['repeats a name', 'def main(count, count):'],
        ])('keeps every row while the signature %s', (_case, code) => {
            open('def main(count):\n    pass\n', { count: 'variables.count' });

            editCode(code);

            expect(rows()).toEqual([{ key: 'count', value: 'variables.count' }]);
        });

        it('syncs the test values in Test mode, and the Input List gets them when it is left', () => {
            open('def main(count):\n    pass\n', { count: 'variables.count' });
            toggleTestMode(true);

            editCode('def main(count, extra):\n    pass\n');
            expect(rows('test_input').map((row) => row.key)).toEqual(['count', 'extra']);

            toggleTestMode(false);
            expect(rows()).toEqual([
                { key: 'count', value: 'variables.count' },
                { key: 'extra', value: 'variables.' },
            ]);
        });

        it('does not sync in a read-only version preview', () => {
            open('def main(count):\n    pass\n', { count: 'variables.count' }, true);

            editCode('def main(total):\n    pass\n');

            expect(rows()).toEqual([{ key: 'count', value: 'variables.count' }]);
        });
    });

    describe('when the Input List changes', () => {
        const CODE = 'def main(count: int, *args):\n    return count\n';

        it('rewrites only the signature when a row is renamed, added or removed', () => {
            open(CODE, { count: 'variables.count' });

            typeKey(0, 'total');
            expect(panel.pythonCode).toBe('def main(total: int, *args):\n    return count\n');

            click('.add-pair-btn');
            typeKey(1, 'name');
            expect(panel.pythonCode).toBe('def main(total: int, name, *args):\n    return count\n');

            click('.delete-icon', 0);
            expect(panel.pythonCode).toBe('def main(name, *args):\n    return count\n');
            expect(panel.isDirty()).toBe(true);
        });

        it('renames the parameter of that name whatever the order of the rows', () => {
            open('def main(a: int, b: str = "x"):\n    pass\n', { b: 'variables.b', a: 'variables.a' });

            typeKey(0, 'c');

            expect(panel.pythonCode).toBe('def main(a: int, c: str = "x"):\n    pass\n');
        });

        it('waits while a key is not a valid name yet, then applies the rename', () => {
            open(CODE, { count: 'variables.count' });

            typeKey(0, 'count-');
            expect(panel.pythonCode).toBe(CODE);

            typeKey(0, 'counter');
            expect(panel.pythonCode).toBe('def main(counter: int, *args):\n    return count\n');
        });

        it('leaves the code alone rather than add a parameter without a default after a defaulted one', () => {
            const code = 'def main(a, b="x"):\n    pass\n';
            open(code, { a: 'variables.a', b: 'variables.b' });

            click('.add-pair-btn');
            typeKey(2, 'c');

            expect(panel.pythonCode).toBe(code);
        });

        // The node reads secret 7: without Secrets:Use the backend refuses a change to its code.
        it('renames the row but leaves code that reads secrets alone for a user without Secrets:Use', () => {
            open(CODE, { count: 'variables.count' }, false, false);

            typeKey(0, 'total');

            expect(rows()).toEqual([{ key: 'total', value: 'variables.count' }]);
            expect(panel.createUpdatedNode().data.code).toBe(CODE);
        });

        it('leaves a signature edit still waiting for its sync to the code editor', () => {
            open(CODE, { count: 'variables.count' });

            panel.onPythonCodeChange('def main(count: int, extra, *args):\n    return count\n');
            typeKey(0, 'total');

            expect(panel.pythonCode).toBe('def main(count: int, extra, *args):\n    return count\n');
        });
    });

    describe('dirty state of the Input List', () => {
        // No main(): the rows never rewrite the code, so only the Input List can make the panel dirty.
        const CODE_WITHOUT_MAIN = '# no entrypoint yet\n';

        it('stays clean when the only row of a node without inputs is removed', () => {
            open(CODE_WITHOUT_MAIN, {});

            click('.delete-icon', 0);

            expect(rows()).toEqual([]);
            expect(panel.isDirty()).toBe(false);
        });

        it('stays clean when Add Input adds a row that is left empty', () => {
            open(CODE_WITHOUT_MAIN, {});

            click('.add-pair-btn');

            expect(rows().length).toBe(2);
            expect(panel.isDirty()).toBe(false);
        });

        it('turns dirty when a row of a node without inputs is named', () => {
            open(CODE_WITHOUT_MAIN, {});

            typeKey(0, 'topic');

            expect(panel.pythonCode).toBe(CODE_WITHOUT_MAIN);
            expect(panel.isDirty()).toBe(true);
        });

        it('turns dirty when the variable path of a named row changes', () => {
            open(CODE_WITHOUT_MAIN, { topic: 'variables.topic' });
            const valueInput = fixture.nativeElement.querySelector(
                'input[aria-autocomplete="list"]'
            ) as HTMLInputElement;

            valueInput.value = 'subject';
            valueInput.dispatchEvent(new Event('input'));
            fixture.detectChanges();

            expect(panel.createUpdatedNode().input_map).toEqual({ topic: 'variables.subject' });
            expect(panel.isDirty()).toBe(true);
        });

        it('turns dirty when a named row is removed', () => {
            open(CODE_WITHOUT_MAIN, { topic: 'variables.topic' });

            click('.delete-icon', 0);

            expect(panel.isDirty()).toBe(true);
        });
    });
});

describe('PythonNodePanelComponent venv selection', () => {
    function venv(id: number, name: string, status: VenvStatus): Venv {
        return { id, name, libs: [], status, error: null, owner: null, created_at: null, is_favorite: false };
    }

    const BUILDING = venv(5, 'ml base', 'processing');
    const READY = venv(6, 'web', 'completed');
    const QUEUED = venv(7, 'queued base', 'declared');
    const WAITING = venv(8, 'waits for a custom library', 'waiting');

    /** The panel with a stubbed sandbox and a dialog that answers `confirmed` without opening. */
    function create(confirmed: boolean, venvs: Venv[] = [BUILDING, READY]) {
        const confirm = vi.fn(() => of(confirmed));
        const getVenvs = (): Observable<Venv[]> => of(venvs);
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
                { provide: VenvsApiService, useValue: { getVenvs } },
                { provide: ConfirmationDialogService, useValue: { confirm } },
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, { set: { template: '', imports: [] } });
        const fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', pythonNode);
        fixture.detectChanges();
        return { panel: fixture.componentInstance, confirm };
    }

    // Declared means the build has not even started: the flow waits just the same, so the warning covers it too.
    it.each([
        { status: 'still building', venv: BUILDING },
        { status: 'not started building yet', venv: QUEUED },
        { status: 'waiting for a custom library to build', venv: WAITING },
    ])('warns before a venv $status is used, and keeps it once the warning is accepted', ({ venv: chosen }) => {
        const { panel, confirm } = create(true, [BUILDING, QUEUED, WAITING, READY]);

        // The picker writes the value and then reports it, so the test does the same.
        panel.form.get('venv')!.setValue(chosen.id);
        panel.onVenvChanged(chosen.id);

        expect(confirm).toHaveBeenCalledOnce();
        expect(panel.form.get('venv')!.value).toBe(chosen.id);
    });

    it('puts the previous venv back when the warning is declined', () => {
        const { panel } = create(false);
        panel.form.get('venv')!.setValue(READY.id);
        panel.onVenvChanged(READY.id);

        // The picker writes before asking, so declining has to undo the write.
        panel.form.get('venv')!.setValue(BUILDING.id);
        panel.onVenvChanged(BUILDING.id);

        expect(panel.form.get('venv')!.value).toBe(READY.id);
    });

    it('says nothing about a venv that is built', () => {
        const { panel, confirm } = create(true);

        panel.form.get('venv')!.setValue(READY.id);
        panel.onVenvChanged(READY.id);

        expect(confirm).not.toHaveBeenCalled();
        expect(panel.form.get('venv')!.value).toBe(READY.id);
    });
});

describe('PythonNodePanelComponent code that reads secrets', () => {
    let fixture: ComponentFixture<PythonNodePanelComponent>;

    /** The real panel template, for a node whose code reads secret 7; the controls not checked are unknown elements. */
    function open(canUseSecrets: boolean): void {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode) => resource !== ResourceCode.Secrets || canUseSecrets,
                        canEditSecrets: () => canUseSecrets,
                    },
                },
                { provide: VenvsApiService, useValue: { getVenvs: () => of([]) } },
                {
                    provide: SecretsStorageService,
                    useValue: { namesForIds: () => ['STRIPE_KEY'], canUseSecret: () => canUseSecrets },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, {
            set: {
                imports: [CodeEditorComponent, VenvSelectStubComponent, InputMapStubComponent],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', pythonNode);
        fixture.detectChanges();
    }

    function locks(): { codeEditor: boolean; venv: boolean } {
        const query = <T>(type: new (...args: never[]) => T): T =>
            fixture.debugElement.query(By.directive(type)).componentInstance as T;
        return {
            codeEditor: query(CodeEditorComponent).readOnly,
            venv: query(VenvSelectStubComponent).readonly(),
        };
    }

    it.each([
        { user: 'without', canUseSecrets: false, locked: true },
        { user: 'with', canUseSecrets: true, locked: false },
    ])('locks the code and venv=$locked for a user $user Secrets:Use', ({ canUseSecrets, locked }) => {
        open(canUseSecrets);

        expect(locks()).toEqual({ codeEditor: locked, venv: locked });
    });
});

describe('PythonNodePanelComponent secrets the user cannot see', () => {
    let fixture: ComponentFixture<PythonNodePanelComponent>;

    // The backend reads a secret the user can't see as `{ id: null, name }`; the node keeps it as a null id.
    const NODE_WITH_HIDDEN_SECRET = mapPythonNodeToModel({
        ...STORED_NODE,
        python_code: {
            ...STORED_NODE.python_code,
            secrets: [
                { id: null, name: 'PAYROLL_KEY' },
                { id: 7, name: 'STRIPE_KEY' },
            ],
        },
    });
    const SECRET_NAMES: Record<number, string> = { 7: 'STRIPE_KEY', 8: 'DB_PASS' };

    /** The real panel template and the real secrets field, for a user who may use the secrets they see. */
    function open(): PythonNodePanelComponent {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
                { provide: VenvsApiService, useValue: { getVenvs: () => of([]) } },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        getSecrets: () => of([]),
                        selectItems: () => [
                            { name: 'STRIPE_KEY', value: 7 },
                            { name: 'DB_PASS', value: 8 },
                        ],
                        namesForIds: (ids: number[]) => ids.map((id) => SECRET_NAMES[id]).filter(Boolean),
                        canUseSecret: () => true,
                        isBinned: () => false,
                    },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        TestBed.overrideComponent(PythonNodePanelComponent, {
            set: {
                imports: [
                    CodeEditorComponent,
                    VenvSelectStubComponent,
                    InputMapStubComponent,
                    NodeSecretsFieldComponent,
                ],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', NODE_WITH_HIDDEN_SECRET);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    function lockedSecretRows(): { name: string; label: string | null }[] {
        const field = (fixture.nativeElement as HTMLElement).querySelector('app-node-secrets-field')!;
        return Array.from(field.querySelectorAll<HTMLElement>('.hidden-secret')).map((row) => ({
            name: row.textContent!.trim(),
            label: row.querySelector('[role="img"]')?.getAttribute('aria-label') ?? null,
        }));
    }

    it('shows the hidden secret by name with a lock, apart from the secrets that can be picked', () => {
        open();

        expect(lockedSecretRows()).toEqual([{ name: 'PAYROLL_KEY', label: "You don't have access to this secret" }]);
        expect(fixture.nativeElement.querySelector('.secrets-trigger__text').textContent.trim()).toBe('1 selected');
    });

    it('keeps the hidden secret, id and name, when the node is saved unchanged', () => {
        const saved = open().onSave()!;

        expect(saved.data.secret_ids).toEqual([7, null]);
        expect(saved.data.secret_names).toEqual(['STRIPE_KEY', 'PAYROLL_KEY']);
    });

    it('keeps the hidden secret next to the secrets the user picks', () => {
        const panel = open();

        panel.onSecretsChange([8]);
        fixture.detectChanges();
        const saved = panel.onSave()!;

        expect(saved.data.secret_ids).toEqual([8, null]);
        expect(saved.data.secret_names).toEqual(['DB_PASS', 'PAYROLL_KEY']);
        expect(lockedSecretRows().map((row) => row.name)).toEqual(['PAYROLL_KEY']);
    });
});

/** jsdom has no ResizeObserver, which the selects and the files picker rendered here observe. */
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('PythonNodePanelComponent files', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    it('saves the node with the picks of its Files field', () => {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: false },
                { provide: PermissionsService, useValue: { can: () => true, canEditSecrets: () => true } },
                { provide: VenvsApiService, useValue: { getVenvs: () => of([]) } },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        getSecrets: () => of([]),
                        selectItems: () => [],
                        namesForIds: () => [],
                        canUseSecret: () => true,
                        isBinned: () => false,
                    },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        // The panel's real template and fields; only the Monaco editor is left empty.
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        provideFlowFiles();
        const fixture = TestBed.createComponent(PythonNodePanelComponent);
        fixture.componentRef.setInput('node', {
            ...mapPythonNodeToModel(STORED_NODE),
            graphStorageFilePermissions: [null],
        });
        fixture.detectChanges();

        toggleFlowFile(fixture, 'notes.txt');
        const picks = fixture.componentInstance.onSaveSilently()?.graphStorageFilePermissions;

        expect(picks).toHaveLength(2);
        expect(picks).toEqual(expect.arrayContaining([null, 21]));
    });
});
