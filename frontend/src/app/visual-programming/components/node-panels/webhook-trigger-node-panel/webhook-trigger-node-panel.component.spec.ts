import { OverlayContainer } from '@angular/cdk/overlay';
import { NgTemplateOutlet } from '@angular/common';
import { HttpErrorResponse, provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ApplicationRef, NO_ERRORS_SCHEMA, Provider, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ReactiveFormsModule } from '@angular/forms';
import { By } from '@angular/platform-browser';
import { CustomInputComponent, ExecutionTimeoutFormField, WebhookLegacyUrlComponent } from '@shared/components';
import { ActionCode, ResourceCode, WebhookTriggerModel } from '@shared/models';
import { SecretsStorageService } from '@shared/services';
import { SECRET_CODE_NEEDS_USE_MESSAGE } from '@shared/utils';
import { Subject } from 'rxjs';

import { GraphDto } from '../../../../features/flows/models/graph.model';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { typeIntoExecutionTimeout } from '../../../../shared/components/execution-timeout-field/execution-timeout-field.testing';
import { RuffDiagnosticsService } from '../../../../shared/ruff-linter/services/ruff-diagnostics.service';
import { RuffWasmService } from '../../../../shared/ruff-linter/services/ruff-wasm.service';
import {
    provideLoadedExecutionTimeoutLimits,
    TEST_EXECUTION_TIMEOUT_LIMITS,
} from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { CodeEditorComponent } from '../../../../user-settings-page/tools/custom-tool-editor/code-editor/code-editor.component';
import { WebhookTriggerNodeModel } from '../../../core/models/node.model';
import { GetWebhookTriggerNodeRequest } from '../../../core/models/webhook-trigger';
import { FLOW_EDITOR_PREVIEW } from '../../../core/providers/flow-editor-preview.token';
import { FlowService } from '../../../services/flow.service';
import { TRIGGER_NODES_NEED_USE_MESSAGE } from '../../../services/flow-readonly.service';
import { PollEvent, PythonCodeRunService } from '../../../services/python-code-run.service';
import { SavedFlowStateService } from '../../../services/saved-flow-state.service';
import { SidePanelService } from '../../../services/side-panel.service';
import { FieldChange, NodeDiffStatus } from '../../../utils/diff';
import { mapWebhookTriggerNodeToModel } from '../../../utils/load/nodes/webhook-trigger-node.mapper';
import { FIX_TEST_PAYLOAD_JSON_MESSAGE, formatTestPayload } from '../../../utils/test-run';
import {
    FLOW_ACTIONS_WITH_USE,
    FLOW_ACTIONS_WITHOUT_USE,
    grantPermissions,
} from '../../../utils/testing/permissions.fixture';
import { CodeDiffViewComponent } from '../../code-diff-view/code-diff-view.component';
import {
    codeMarkDescriptions,
    renderCodeDiffViewWithStubEditor,
    shownCodeDiffs,
} from '../../code-diff-view/code-diff-view.testing';
import { DiffFieldMarkComponent } from '../../diff-field-mark/diff-field-mark.component';
import { provideChangesTabDiff } from '../../missing-reference-note/missing-reference-note.testing';
import { PythonCodeTestRun } from '../shared/python-code-test-run/python-code-test-run';
import {
    PYTHON_CODE_RUNNING_MESSAGE,
    SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE,
    SAVE_NODE_BEFORE_CODE_RUN_MESSAGE,
    SAVE_TO_RUN_LATEST_CODE_MESSAGE,
    STORED_GRAPH_OUTDATED_MESSAGE,
} from '../shared/python-code-test-run/stored-python-code';
import { StorageGrantsFieldComponent } from '../shared/storage-grants-field/storage-grants-field.component';
import {
    INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE,
    TEST_PAYLOAD_SAVED_OTHER_CHANGES_NOT_SAVED_MESSAGE,
    TriggerTestPayloadState,
} from '../shared/test-payload-section/trigger-test-payload.state';
import { WebhookTriggerCardComponent } from '../shared/webhook-trigger-card/webhook-trigger-card.component';
import { RUN_PYTHON_CODE_LABEL, WebhookTriggerNodePanelComponent } from './webhook-trigger-node-panel.component';

const SAVED_PAYLOAD = { order: { id: '104' } };

const DTO: GetWebhookTriggerNodeRequest = {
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
    test_payload: SAVED_PAYLOAD,
    created_at: '2026-01-01T00:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** The template-facing members the panel's test payload editor binds to. */
interface TestPayloadPanel {
    testPayload: TriggerTestPayloadState;
    onTestPayloadTextChange(text: string): void;
}

/**
 * Clicks the expand icon of the test payload card in the left column of the widened panel, which swaps the payload
 * into the big pane. The card is an unknown element in these specs, so its output is fired as its click would.
 */
function expandTestPayloadCard(fixture: ComponentFixture<WebhookTriggerNodePanelComponent>): void {
    fixture.debugElement.query(By.css('.form-fields app-test-payload-section')).triggerEventHandler('expand');
    fixture.detectChanges();
}

describe('WebhookTriggerNodePanelComponent test payload', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;
    let panel: WebhookTriggerNodePanelComponent;
    let toast: Record<string, ReturnType<typeof vi.fn>>;

    beforeEach(() => {
        toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: toast },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, canEditSecrets: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        secrets: signal([]),
                        namesForIds: () => [],
                        getSecrets: vi.fn(),
                        selectItems: () => [],
                        isBinned: () => false,
                    },
                },
            ],
        });
        // The editors (Monaco) and shared controls are not under test: only the panel's state wiring is.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        panel = fixture.componentInstance;
        fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel(DTO));
        fixture.detectChanges();
    });

    function editor(): TestPayloadPanel {
        return panel as unknown as TestPayloadPanel;
    }

    function savedTestPayload(): WebhookTriggerNodeModel['data']['test_payload'] {
        return panel.onSaveSilently()!.data.test_payload;
    }

    it('saves the stored entrypoint and global kwargs it does not edit', () => {
        fixture.componentRef.setInput(
            'node',
            mapWebhookTriggerNodeToModel({
                ...DTO,
                python_code: { ...DTO.python_code, entrypoint: 'run', global_kwargs: { retries: 3 } },
            })
        );
        fixture.detectChanges();

        const saved = panel.createUpdatedNode().data.python_code;

        expect([saved.entrypoint, saved.global_kwargs]).toEqual(['run', { retries: 3 }]);
    });

    it('shows the saved payload and saves it unchanged while not edited', () => {
        expect(editor().testPayload.text()).toBe(formatTestPayload(SAVED_PAYLOAD));
        expect(panel.isDirty()).toBe(false);
        expect(savedTestPayload()).toEqual(SAVED_PAYLOAD);
    });

    it('saves an edited payload that parses', () => {
        editor().onTestPayloadTextChange('{"order": {"id": "200"}}');

        expect(panel.isDirty()).toBe(true);
        expect(savedTestPayload()).toEqual({ order: { id: '200' } });
    });

    it('stays dirty with an invalid edit, keeps the saved payload and says it was not saved', () => {
        editor().onTestPayloadTextChange('{"order": ');
        expect(panel.isDirty()).toBe(true);

        const savedNode = panel.onSave();

        expect(savedNode!.data.test_payload).toEqual(SAVED_PAYLOAD);
        expect(toast['warning']).toHaveBeenCalledWith(INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE);
        // Still not saved: the panel keeps counting it as an unsaved change.
        expect(panel.isDirty()).toBe(true);
    });

    it('says an invalid payload edit was not saved on Ctrl+S as well', () => {
        panel.form.patchValue({ node_name: 'Renamed' });
        editor().onTestPayloadTextChange('{"order": ');

        const savedNode = panel.onSaveSilently();

        expect(savedNode!.node_name).toBe('Renamed');
        expect(savedNode!.data.test_payload).toEqual(SAVED_PAYLOAD);
        expect(toast['warning']).toHaveBeenCalledTimes(1);
        expect(toast['warning']).toHaveBeenCalledWith(INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE);
        expect(panel.isDirty()).toBe(true);
    });

    it('is clean again once an invalid edit is fixed back to the saved payload', () => {
        editor().onTestPayloadTextChange('nope');
        editor().onTestPayloadTextChange(JSON.stringify(SAVED_PAYLOAD));

        expect(panel.isDirty()).toBe(false);
    });

    it('does not warn when a valid edit is saved', () => {
        editor().onTestPayloadTextChange('{}');

        panel.onSaveSilently();
        panel.onSave();

        expect(toast['warning']).not.toHaveBeenCalled();
    });

    describe('while the form is invalid', () => {
        const EDITED_PAYLOAD = { order: { id: '200' } };

        function invalidateForm(): void {
            panel.form.patchValue({ node_name: '' });
            expect(panel.form.invalid).toBe(true);
        }

        it('onSave (close, Esc, autosave) saves a valid payload edit alone onto the last saved node', () => {
            const lastSavedNode = panel.node();
            invalidateForm();
            editor().onTestPayloadTextChange(JSON.stringify(EDITED_PAYLOAD));

            const savedNode = panel.onSave();

            expect(savedNode).toEqual({
                ...lastSavedNode,
                data: { ...lastSavedNode.data, test_payload: EDITED_PAYLOAD },
            });
            expect(toast['warning']).toHaveBeenCalledTimes(1);
            expect(toast['warning']).toHaveBeenCalledWith(TEST_PAYLOAD_SAVED_OTHER_CHANGES_NOT_SAVED_MESSAGE);
            // The other edits are still unsaved; the payload is not saved again.
            expect(panel.isDirty()).toBe(true);
            expect(panel.onSave()).toBeNull();
            expect(toast['warning']).toHaveBeenCalledTimes(1);
        });

        it('onSaveSilently (Ctrl+S) saves nothing and leaves every edit as it was', () => {
            invalidateForm();
            editor().onTestPayloadTextChange(JSON.stringify(EDITED_PAYLOAD));

            expect(panel.onSaveSilently()).toBeNull();

            expect(toast['warning']).not.toHaveBeenCalled();
            expect(panel.isDirty()).toBe(true);
            expect(panel.form.value).toEqual(expect.objectContaining({ node_name: '' }));
            expect(editor().testPayload.text()).toBe(JSON.stringify(EDITED_PAYLOAD));
            expect(editor().testPayload.isEdited()).toBe(true);
            // The payload edit is still unsaved: closing the panel saves it.
            expect(panel.onSave()!.data.test_payload).toEqual(EDITED_PAYLOAD);
        });

        it('shows no toast when the payload was the only edit', () => {
            fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel({ ...DTO, node_name: '' }));
            fixture.detectChanges();
            expect(panel.form.invalid).toBe(true);
            editor().onTestPayloadTextChange(JSON.stringify(EDITED_PAYLOAD));

            panel.onSave();

            expect(toast['warning']).not.toHaveBeenCalled();
            expect(panel.isDirty()).toBe(false);
        });

        it('saves nothing for payload text that is not valid JSON', () => {
            invalidateForm();
            editor().onTestPayloadTextChange('{"order": ');

            expect(panel.onSave()).toBeNull();
            expect(panel.onSaveSilently()).toBeNull();
            expect(toast['warning']).not.toHaveBeenCalled();
        });

        it('saves nothing when the payload was not edited', () => {
            invalidateForm();

            expect(panel.onSave()).toBeNull();
            expect(panel.onSaveSilently()).toBeNull();
            expect(toast['warning']).not.toHaveBeenCalled();
        });

        it('saves nothing when the payload was edited back to the saved one', () => {
            invalidateForm();
            editor().onTestPayloadTextChange(JSON.stringify(SAVED_PAYLOAD));

            expect(panel.onSave()).toBeNull();
        });

        it('saves the whole node, payload included, once the form is valid again', () => {
            invalidateForm();
            editor().onTestPayloadTextChange(JSON.stringify(EDITED_PAYLOAD));
            panel.onSave();

            panel.form.patchValue({ node_name: 'Fixed name' });
            const savedNode = panel.onSave();

            expect(savedNode!.node_name).toBe('Fixed name');
            expect(savedNode!.data.test_payload).toEqual(EDITED_PAYLOAD);
            expect(panel.isDirty()).toBe(false);
        });
    });
});

describe('WebhookTriggerNodePanelComponent storage', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: { warning: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, canEditSecrets: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), namesForIds: () => [], getSecrets: vi.fn() },
                },
            ],
        });
        // Real panel template; the other controls render as unknown elements.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: { imports: [NgTemplateOutlet], schemas: [NO_ERRORS_SCHEMA] },
        });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel(DTO));
        fixture.detectChanges();
    });

    it('always shows the file access boxes, with no switch to turn storage on', () => {
        const host: HTMLElement = fixture.nativeElement;

        expect(host.querySelector('app-storage-grants-field')).not.toBeNull();
        expect(host.querySelector('app-toggle-switch')).toBeNull();
    });
});

describe('WebhookTriggerNodePanelComponent code editor header', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: {} },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, canEditSecrets: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        secrets: signal([]),
                        namesForIds: () => [],
                        getSecrets: vi.fn(),
                        selectItems: () => [],
                        isBinned: () => false,
                    },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        // Real panel template, but only the code editor is a real (empty, Monaco-free) component: the
        // other controls render as unknown elements.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: { imports: [NgTemplateOutlet, CodeEditorComponent], schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel(DTO));
    });

    function codeEditors(): CodeEditorComponent[] {
        return fixture.debugElement
            .queryAll(By.directive(CodeEditorComponent))
            .map((editorElement) => editorElement.componentInstance as CodeEditorComponent);
    }

    it('uses the JSON-style header for the code card of the small panel', () => {
        fixture.detectChanges();

        const editors = codeEditors();
        expect(editors).toHaveLength(1);
        expect(editors[0].compactHeader()).toBe(true);
    });

    it('uses the JSON-style header for the code editor in the big pane of the expanded panel', () => {
        fixture.componentRef.setInput('isExpanded', true);
        fixture.detectChanges();

        const editors = codeEditors();
        expect(editors).toHaveLength(1);
        expect(editors[0].expandLabel()).toBe('Swap with test payload');
        expect(editors[0].compactHeader()).toBe(true);
    });

    it('uses the JSON-style header for the code card moved to the left column of the expanded panel', () => {
        fixture.componentRef.setInput('isExpanded', true);
        fixture.detectChanges();
        expandTestPayloadCard(fixture);

        const editors = codeEditors();
        expect(editors).toHaveLength(1);
        expect(editors[0].editorHeight()).toBe(220);
        expect(editors[0].compactHeader()).toBe(true);
    });
});

describe('WebhookTriggerNodePanelComponent code on the Changes tab of a version preview', () => {
    const CODE_CHANGE: FieldChange = {
        path: 'python_code.code',
        field: 'python_code.code',
        status: 'changed',
        current: 'def main(trigger_payload): pass\n',
        version: 'def main(trigger_payload): return 1\n',
    };
    const EXPAND_HINT = 'Expand editor to see the changes.';

    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;

    /** The panel's real template with the code editor (empty, Monaco-free), the mark and the diff view real. */
    function open(diff: Provider[], layout: 'narrow' | 'widened' | 'widened, payload in the big pane'): HTMLElement {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: FLOW_EDITOR_PREVIEW, useValue: true },
                { provide: ToastService, useValue: {} },
                {
                    provide: PermissionsService,
                    useValue: { can: () => true, canAny: () => true, canEditSecrets: () => false },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        secrets: signal([]),
                        namesForIds: () => [],
                        getSecrets: vi.fn(),
                        selectItems: () => [],
                        isBinned: () => false,
                    },
                },
                ...diff,
            ],
        });
        renderCodeDiffViewWithStubEditor();
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: {
                imports: [NgTemplateOutlet, CodeEditorComponent, DiffFieldMarkComponent, CodeDiffViewComponent],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel(DTO));
        fixture.componentRef.setInput('isExpanded', layout !== 'narrow');
        fixture.detectChanges();
        if (layout === 'widened, payload in the big pane') expandTestPayloadCard(fixture);
        return fixture.nativeElement;
    }

    const onChangesTab = (status: NodeDiffStatus, fields: FieldChange[]): Provider[] => [
        provideChangesTabDiff({ status, fields }),
    ];
    const codeEditors = (root: HTMLElement): number => root.querySelectorAll('app-code-editor').length;

    it("marks the code card of the narrow panel, pointing to the editor's expand button", () => {
        const root = open(onChangesTab('changed', [CODE_CHANGE]), 'narrow');

        expect(codeMarkDescriptions(root)).toEqual([EXPAND_HINT]);
        expect(shownCodeDiffs(fixture.debugElement)).toEqual([]);
    });

    it('shows the diff of the current canvas code and the version code in the big pane of the widened panel', () => {
        const root = open(onChangesTab('changed', [CODE_CHANGE]), 'widened');

        expect(shownCodeDiffs(fixture.debugElement)).toEqual([
            { current: 'def main(trigger_payload): pass\n', version: 'def main(trigger_payload): return 1\n' },
        ]);
        expect(codeEditors(root)).toBe(0);
        expect(codeMarkDescriptions(root)).toEqual([]);
    });

    it("marks the code card moved to the left column by the swap, pointing to the editor's expand button", () => {
        const root = open(onChangesTab('changed', [CODE_CHANGE]), 'widened, payload in the big pane');

        expect(codeMarkDescriptions(root)).toEqual([EXPAND_HINT]);
        expect(shownCodeDiffs(fixture.debugElement)).toEqual([]);
    });

    const KEEPS_EDITOR = [
        {
            case: 'the code is unchanged',
            diff: onChangesTab('changed', [{ ...CODE_CHANGE, path: 'node_name', field: 'node_name' }]),
        },
        { case: 'the node is added', diff: onChangesTab('added', [CODE_CHANGE]) },
        { case: 'the node is removed', diff: onChangesTab('deleted', [CODE_CHANGE]) },
        { case: 'off the Changes tab (Preview tab, live editor)', diff: [] },
    ].flatMap((keeps) => (['narrow', 'widened'] as const).map((layout) => ({ ...keeps, layout })));

    it.each(KEEPS_EDITOR)('keeps the normal code editor when $case ($layout)', ({ diff, layout }) => {
        const root = open(diff, layout);

        expect(codeEditors(root)).toBe(1);
        expect(codeMarkDescriptions(root)).toEqual([]);
        expect(shownCodeDiffs(fixture.debugElement)).toEqual([]);
    });
});

describe('WebhookTriggerNodePanelComponent code that reads secrets', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;

    /** The real template with the real storage section and an empty code editor, for a node reading a secret. */
    function open(canUseSecrets: boolean): void {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: {} },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode) => resource !== ResourceCode.Secrets || canUseSecrets,
                        canAny: () => true,
                        canEditSecrets: () => canUseSecrets,
                    },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        secrets: signal([]),
                        namesForIds: () => [],
                        getSecrets: vi.fn(),
                        selectItems: () => [],
                        isBinned: () => false,
                    },
                },
                { provide: RuffWasmService, useValue: { check: () => Promise.resolve([]) } },
                { provide: RuffDiagnosticsService, useValue: { setMarkers: () => {}, hasSyntaxErrors: () => false } },
            ],
        });
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: {
                imports: [NgTemplateOutlet, CodeEditorComponent],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput(
            'node',
            mapWebhookTriggerNodeToModel({
                ...DTO,
                python_code: { ...DTO.python_code, secrets: [{ id: 7, name: 'STRIPE_KEY' }] },
            })
        );
        fixture.detectChanges();
    }

    function codeEditor(): CodeEditorComponent {
        return fixture.debugElement.query(By.directive(CodeEditorComponent)).componentInstance as CodeEditorComponent;
    }

    it.each([
        { canUseSecrets: false, locked: true },
        { canUseSecrets: true, locked: false },
    ])('locks the code, saying why, without Secrets:Use ($canUseSecrets)', ({ canUseSecrets, locked }) => {
        open(canUseSecrets);

        expect(codeEditor().readOnly).toBe(locked);
        expect((fixture.nativeElement as HTMLElement).textContent?.includes(SECRET_CODE_NEEDS_USE_MESSAGE)).toBe(
            locked
        );
    });
});

describe('WebhookTriggerNodePanelComponent run python code', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;
    let start$: Subject<{ execution_id: string }>;
    let poll$: Subject<PollEvent>;
    let runService: { runPythonCode: ReturnType<typeof vi.fn>; pollResultWithEvents: ReturnType<typeof vi.fn> };
    let canUpdateFlows: boolean;

    /** The members the template binds the run action and its terminal to. */
    interface RunCodePanel {
        codeTestRun: PythonCodeTestRun;
        runCodeBlocker(): string | null;
        onTestPayloadTextChange(text: string): void;
        expandPane(pane: 'code' | 'payload'): void;
    }

    beforeEach(() => {
        canUpdateFlows = true;
        start$ = new Subject();
        poll$ = new Subject();
        runService = { runPythonCode: vi.fn(() => start$), pollResultWithEvents: vi.fn(() => poll$) };
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                { provide: ToastService, useValue: { warning: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: { can: () => canUpdateFlows, canAny: () => true, canEditSecrets: () => true },
                },
                {
                    provide: SecretsStorageService,
                    useValue: {
                        secrets: signal([]),
                        namesForIds: () => [],
                        getSecrets: vi.fn(),
                        selectItems: () => [],
                        isBinned: () => false,
                    },
                },
                { provide: PythonCodeRunService, useValue: runService },
            ],
        });
        // Real panel template; the code editor is a real (empty, Monaco-free) component so its inputs can be
        // read, the other controls (the terminal included) render as unknown elements.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: { imports: [NgTemplateOutlet, CodeEditorComponent], schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        bindStoredGraph(asStored(DTO));
    });

    /** `node` as the backend returns it after a save: DRF's CharField stores the code stripped. */
    function asStored(
        node: GetWebhookTriggerNodeRequest,
        pythonCode: Partial<GetWebhookTriggerNodeRequest['python_code']> = {}
    ): GetWebhookTriggerNodeRequest {
        const stored = { ...node.python_code, ...pythonCode };
        return { ...node, python_code: { ...stored, code: stored.code.trim() } };
    }

    /** What the flows page binds: its graph as the backend last returned it. */
    function bindStoredGraph(...webhookNodes: GetWebhookTriggerNodeRequest[]): void {
        TestBed.inject(FlowService).bindSavedGraph(
            signal({ webhook_trigger_node_list: webhookNodes } as unknown as GraphDto)
        );
    }

    function open(node: WebhookTriggerNodeModel = mapWebhookTriggerNodeToModel(DTO)): RunCodePanel {
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        return fixture.componentInstance as unknown as RunCodePanel;
    }

    function panel(): WebhookTriggerNodePanelComponent {
        return fixture.componentInstance;
    }

    function codeEditor(): CodeEditorComponent {
        return fixture.debugElement.query(By.directive(CodeEditorComponent)).componentInstance as CodeEditorComponent;
    }

    function terminals(): number {
        return fixture.debugElement.queryAll(By.css('app-python-terminal')).length;
    }

    function logMessages(runPanel: RunCodePanel): string[] {
        return runPanel.codeTestRun.logs().map((entry) => `${entry.type}: ${entry.message}`);
    }

    function runFromEditor(): void {
        codeEditor().action.emit();
        fixture.detectChanges();
    }

    function openExpanded(node: WebhookTriggerNodeModel = mapWebhookTriggerNodeToModel(DTO)): RunCodePanel {
        const runPanel = open(node);
        fixture.componentRef.setInput('isExpanded', true);
        fixture.detectChanges();
        return runPanel;
    }

    it('offers no run action in the small panel', () => {
        open();

        expect(codeEditor().actionIcon()).toBeNull();
    });

    it('puts "Run python code" in the code editor header, enabled for a saved node with a valid payload', () => {
        openExpanded();

        expect(codeEditor().actionIcon()).toBe('play-outline');
        expect(codeEditor().actionLabel()).toBe(RUN_PYTHON_CODE_LABEL);
        expect(codeEditor().actionDisabledReason()).toBeNull();
    });

    it('shows the action on the code editor of both expanded layouts', () => {
        openExpanded();
        expect(codeEditor().actionIcon()).toBe('play-outline');

        (panel() as unknown as RunCodePanel).expandPane('payload');
        fixture.detectChanges();
        expect(codeEditor().actionIcon()).toBe('play-outline');
    });

    it('is hidden for a user who cannot edit the flow', () => {
        canUpdateFlows = false;
        open();

        expect(codeEditor().actionIcon()).toBeNull();
    });

    describe('disabled reason', () => {
        it('asks to save the node when it is new', () => {
            const runPanel = open({ ...mapWebhookTriggerNodeToModel(DTO), id: 'new-node', backendId: null });

            expect(runPanel.runCodeBlocker()).toBe(SAVE_NODE_BEFORE_CODE_RUN_MESSAGE);
            expect(codeEditor().actionDisabledReason()).toBe(SAVE_NODE_BEFORE_CODE_RUN_MESSAGE);
        });

        it('asks to save the node for a pasted copy of a saved node', () => {
            // A paste keeps the copied node's data and gets no backend id until it is saved.
            const copied = mapWebhookTriggerNodeToModel(DTO);
            const runPanel = open({ ...copied, id: 'pasted-node', backendId: null });

            expect(runPanel.runCodeBlocker()).toBe(SAVE_NODE_BEFORE_CODE_RUN_MESSAGE);
        });

        it('asks for a graph save for a node that is not in the stored graph (deleted, then restored)', () => {
            bindStoredGraph();
            const runPanel = open();

            expect(runPanel.runCodeBlocker()).toBe(SAVE_GRAPH_BEFORE_CODE_RUN_MESSAGE);
        });

        it('asks to save after a code edit, and clears once the edit is undone', () => {
            const runPanel = open();

            panel().onPythonCodeChange('def main(trigger_payload, **kwargs): return 1');
            expect(runPanel.runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);

            panel().onPythonCodeChange(DTO.python_code.code);
            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('asks to save after a secrets edit', () => {
            const runPanel = open();

            panel().onSecretsChange([7]);
            expect(runPanel.runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
        });

        it('keeps asking after the panel is closed and reopened before the graph is saved', () => {
            open();
            panel().onPythonCodeChange('def main(**kwargs): return 2');
            // Closing the panel puts the edit in the flow, not on the backend.
            const editedNode = panel().onSave()!;
            fixture.destroy();

            const reopened = open(editedNode);

            expect(reopened.runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
        });

        it('clears once the saved graph has the edited code and secrets', () => {
            open();
            panel().onPythonCodeChange('def main(**kwargs): return 2');
            panel().onSecretsChange([9, 7]);

            bindStoredGraph(
                asStored(DTO, {
                    code: 'def main(**kwargs): return 2',
                    secrets: [
                        { id: 7, name: 'A' },
                        { id: 9, name: 'B' },
                    ],
                })
            );
            fixture.detectChanges();

            expect(codeEditor().actionDisabledReason()).toBeNull();
        });

        it('is enabled for code the backend stored stripped of its surrounding whitespace', () => {
            // A new node's default code ends with a newline; the backend keeps it stripped.
            const typed = '\n# handler\ndef main(trigger_payload, **kwargs):\n    return {}\n';
            const node = mapWebhookTriggerNodeToModel({ ...DTO, python_code: { ...DTO.python_code, code: typed } });
            bindStoredGraph(asStored(DTO, { code: typed }));

            const runPanel = open(node);

            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('still sees a change inside the code', () => {
            bindStoredGraph(asStored(DTO, { code: 'def main(trigger_payload):  pass' }));

            expect(open().runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
        });

        it('asks to refresh while the stored graph is outdated (another user saved it)', () => {
            TestBed.inject(FlowService).bindSavedGraph(signal(null));

            expect(open().runCodeBlocker()).toBe(STORED_GRAPH_OUTDATED_MESSAGE);
        });

        it('asks to save when undo after a save brings back code the backend no longer has', () => {
            // Saved: the edited code. The flow (after Ctrl+Z) holds the code from before the edit.
            bindStoredGraph(asStored(DTO, { code: 'def main(**kwargs): return 2' }));

            const runPanel = open(mapWebhookTriggerNodeToModel(DTO));

            expect(runPanel.runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);
        });

        it('asks to fix a test payload that is not valid JSON', () => {
            const runPanel = open();

            runPanel.onTestPayloadTextChange('{"order": ');

            expect(runPanel.runCodeBlocker()).toBe(FIX_TEST_PAYLOAD_JSON_MESSAGE);
        });

        it('is not blocked by an unsaved test payload edit: the payload is sent with the run', () => {
            const runPanel = open();

            runPanel.onTestPayloadTextChange('{"order": {"id": "300"}}');

            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('says the code is running while a run is in flight', () => {
            const runPanel = open();

            runFromEditor();

            expect(runPanel.runCodeBlocker()).toBe(PYTHON_CODE_RUNNING_MESSAGE);
            expect(codeEditor().actionDisabledReason()).toBe(PYTHON_CODE_RUNNING_MESSAGE);
        });
    });

    it('runs the stored code of the node, by its backend id, with the test payload as trigger_payload', () => {
        const runPanel = open();
        runPanel.onTestPayloadTextChange('{"order": {"id": "300"}}');

        runFromEditor();

        expect(runService.runPythonCode).toHaveBeenCalledTimes(1);
        expect(runService.runPythonCode).toHaveBeenCalledWith({
            target: { type: 'webhook_trigger_node', id: DTO.id },
            variables: { trigger_payload: { order: { id: '300' } } },
        });
    });

    it('does not run while blocked', () => {
        const runPanel = open();
        runPanel.onTestPayloadTextChange('nope');

        runFromEditor();

        expect(runService.runPythonCode).not.toHaveBeenCalled();
        expect(terminals()).toBe(0);
    });

    describe('execution timeout', () => {
        const TIMED_DTO: GetWebhookTriggerNodeRequest = {
            ...DTO,
            python_code: { ...DTO.python_code, execution_timeout: 90 },
        };

        function timeoutField(): ExecutionTimeoutFormField {
            return (panel() as unknown as { executionTimeout: ExecutionTimeoutFormField }).executionTimeout;
        }

        it('shows the stored timeout of the code, and the default for a code without one', () => {
            open(mapWebhookTriggerNodeToModel(TIMED_DTO));
            expect(timeoutField().control.value).toBe(90);

            open(mapWebhookTriggerNodeToModel(DTO));
            expect(timeoutField().control.value).toBe(TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds);
            expect(panel().onSaveSilently()?.data.python_code.execution_timeout).toBeUndefined();
        });

        it('puts the edited timeout on the code of the node it saves', () => {
            open();

            timeoutField().edit(300);

            expect(panel().onSaveSilently()?.data.python_code.execution_timeout).toBe(300);
        });

        it('saves a timeout still being typed when the panel closes before the input blurs (Esc, switching nodes)', () => {
            open();

            typeIntoExecutionTimeout(timeoutField(), '00:05:00');

            expect(panel().isDirty()).toBe(true);
            expect(panel().onSave()?.data.python_code.execution_timeout).toBe(300);
        });

        it('asks to save after a timeout edit, and clears once it is back to the stored one', () => {
            const runPanel = open();

            timeoutField().edit(300);
            expect(runPanel.runCodeBlocker()).toBe(SAVE_TO_RUN_LATEST_CODE_MESSAGE);

            timeoutField().edit(TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds);
            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('waits for the result as long as the stored code may run', () => {
            bindStoredGraph(asStored(TIMED_DTO));
            openExpanded(mapWebhookTriggerNodeToModel(TIMED_DTO));

            runFromEditor();
            start$.next({ execution_id: 'exec-1' });

            expect(runService.pollResultWithEvents).toHaveBeenCalledWith('exec-1', 90);
        });

        it('waits for a stored code without a timeout as long as the default the backend applies to it', () => {
            openExpanded();

            runFromEditor();
            start$.next({ execution_id: 'exec-1' });

            expect(runService.pollResultWithEvents).toHaveBeenCalledWith(
                'exec-1',
                TEST_EXECUTION_TIMEOUT_LIMITS.defaultSeconds
            );
        });
    });

    describe('Save (the panel shell header button)', () => {
        let requestSaveNode: ReturnType<typeof vi.spyOn>;

        beforeEach(() => {
            requestSaveNode = vi.spyOn(TestBed.inject(SidePanelService), 'requestSaveNode');
        });

        /** What the flows page does after a successful single-node save: the node gets its backend id and the stored graph has it. */
        function completeSave(savedNode: WebhookTriggerNodeModel, backendId: number): void {
            bindStoredGraph(
                asStored({
                    ...DTO,
                    id: backendId,
                    python_code: { ...DTO.python_code, code: savedNode.data.python_code.code },
                })
            );
            fixture.componentRef.setInput('node', { ...savedNode, backendId });
            fixture.detectChanges();
        }

        it('is offered for a new node with no edit, and saves it so its code can run', () => {
            const newNode = { ...mapWebhookTriggerNodeToModel(DTO), id: 'new-node', backendId: null };
            const runPanel = open(newNode);
            expect(panel().isDirty()).toBe(false);
            expect(panel().needsSave()).toBe(true);

            panel().onSaveClick();

            expect(requestSaveNode).toHaveBeenCalledTimes(1);
            const savedNode = requestSaveNode.mock.calls[0][0] as WebhookTriggerNodeModel;
            expect(savedNode).toEqual(expect.objectContaining({ id: 'new-node', backendId: null }));

            completeSave(savedNode, 40);

            expect(panel().needsSave()).toBe(false);
            expect(panel().isDirty()).toBe(false);
            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('is offered after a code or secrets edit and saves the edited node', () => {
            const runPanel = open();
            expect(panel().needsSave()).toBe(false);

            panel().onPythonCodeChange('def main(**kwargs): return 2\n');
            panel().onSecretsChange([7]);
            expect(panel().isDirty()).toBe(true);
            expect(panel().needsSave()).toBe(true);

            panel().onSaveClick();

            const savedNode = requestSaveNode.mock.calls[0][0] as WebhookTriggerNodeModel;
            expect(savedNode.data.python_code).toEqual(
                expect.objectContaining({
                    code: 'def main(**kwargs): return 2\n',
                    secret_ids: [7],
                })
            );
            // Saved into the flow at once, as Ctrl+S does: the panel is clean.
            expect(panel().isDirty()).toBe(false);

            bindStoredGraph(
                asStored(DTO, {
                    code: 'def main(**kwargs): return 2\n',
                    secrets: [{ id: 7, name: 'A' }],
                })
            );

            expect(panel().needsSave()).toBe(false);
            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('saves a test payload edit alone and is then no longer offered', () => {
            const runPanel = open();
            runPanel.onTestPayloadTextChange('{"order": {"id": "300"}}');
            expect(panel().isDirty()).toBe(true);

            panel().onSaveClick();

            const savedNode = requestSaveNode.mock.calls[0][0] as WebhookTriggerNodeModel;
            expect(savedNode.data.test_payload).toEqual({ order: { id: '300' } });
            expect(panel().isDirty()).toBe(false);
            expect(panel().needsSave()).toBe(false);
        });

        it('keeps an invalid test payload edit unsaved and reported, as on close', () => {
            const runPanel = open();
            runPanel.onTestPayloadTextChange('{"order": ');

            panel().onSaveClick();

            const savedNode = requestSaveNode.mock.calls[0][0] as WebhookTriggerNodeModel;
            expect(savedNode.data.test_payload).toEqual(SAVED_PAYLOAD);
            expect(TestBed.inject(ToastService).warning).toHaveBeenCalledWith(INVALID_TEST_PAYLOAD_NOT_SAVED_MESSAGE);
            expect(panel().isDirty()).toBe(true);
        });

        it('saves nothing while the form is invalid, keeping every edit', () => {
            open();
            panel().form.patchValue({ node_name: '' });
            panel().onPythonCodeChange('def main(**kwargs): return 2');

            panel().onSaveClick();

            expect(requestSaveNode).not.toHaveBeenCalled();
            expect(panel().isDirty()).toBe(true);
            expect(panel().form.get('node_name')!.touched).toBe(true);
        });

        it('does not save again while the node is being saved', () => {
            open();
            panel().onPythonCodeChange('def main(**kwargs): return 2');
            TestBed.inject(SidePanelService).markNodeSaving(panel().node().id);

            expect(panel().isSaving()).toBe(true);
            panel().onSaveClick();

            expect(requestSaveNode).not.toHaveBeenCalled();
        });

        it('is not offered to a user who cannot edit the flow', () => {
            canUpdateFlows = false;
            open({ ...mapWebhookTriggerNodeToModel(DTO), id: 'new-node', backendId: null });

            expect(panel().needsSave()).toBe(false);
            panel().onSaveClick();
            expect(requestSaveNode).not.toHaveBeenCalled();
        });

        it('stays clean when a graph save gives the node its backend id', () => {
            open({ ...mapWebhookTriggerNodeToModel(DTO), id: 'new-node', backendId: null });

            completeSave(panel().node(), 41);

            expect(panel().isDirty()).toBe(false);
        });
    });

    describe('terminal', () => {
        it('is not shown in the small panel, even after a run', () => {
            openExpanded();
            codeEditor().action.emit();
            fixture.componentRef.setInput('isExpanded', false);
            fixture.detectChanges();

            expect(terminals()).toBe(0);
        });

        it('is not shown before a run', () => {
            open();

            expect(terminals()).toBe(0);
        });

        it('appears under the code editor once run, and logs a completed run', () => {
            const runPanel = openExpanded();

            runFromEditor();
            start$.next({ execution_id: 'exec-1' });
            poll$.next({
                type: 'result',
                data: {
                    execution_id: 'exec-1',
                    status: 'completed',
                    result_data: '{"handled": true}',
                    returncode: 0,
                    stdout: 'hello',
                    stderr: '',
                },
            });
            fixture.detectChanges();

            expect(terminals()).toBe(1);
            expect(fixture.nativeElement.querySelector('.code-editor-column app-python-terminal')).not.toBeNull();
            expect(logMessages(runPanel)).toEqual([
                'info: Starting function main()...',
                'info: Parameters: {"trigger_payload":{"order":{"id":"104"}}}',
                'stdout: hello',
                'result: {"handled": true}',
            ]);
            expect(runPanel.codeTestRun.status()).toBe('done');
        });

        it('logs a failed run', () => {
            const runPanel = open();

            runFromEditor();
            start$.next({ execution_id: 'exec-1' });
            poll$.next({
                type: 'result',
                data: {
                    execution_id: 'exec-1',
                    status: 'error',
                    result_data: null,
                    returncode: 1,
                    stdout: '',
                    stderr: 'KeyError: order',
                },
            });

            expect(logMessages(runPanel).slice(2)).toEqual([
                'stderr: KeyError: order',
                'error: Code run failed (return code: 1)',
            ]);
            expect(runPanel.codeTestRun.status()).toBe('error');
        });

        it('logs an HTTP error', () => {
            const runPanel = open();
            const httpError = new HttpErrorResponse({ status: 403, url: '/run-python-code/' });

            runFromEditor();
            start$.error(httpError);

            expect(logMessages(runPanel).at(-1)).toBe(`error: Error: ${httpError.message}`);
            expect(runPanel.runCodeBlocker()).toBeNull();
        });

        it('stops a run in flight when another webhook node is selected', () => {
            const runPanel = open();
            runFromEditor();
            expect(runPanel.runCodeBlocker()).toBe(PYTHON_CODE_RUNNING_MESSAGE);

            fixture.componentRef.setInput('node', { ...mapWebhookTriggerNodeToModel(DTO), id: 'other-node' });
            fixture.detectChanges();
            // The first node's run answers after the switch: nothing of it reaches the other node.
            start$.next({ execution_id: 'exec-1' });

            expect(runService.pollResultWithEvents).not.toHaveBeenCalled();
            expect(runPanel.codeTestRun.isRunning()).toBe(false);
            expect(runPanel.codeTestRun.logs()).toEqual([]);
            expect(runPanel.runCodeBlocker()).toBeNull();
            expect(terminals()).toBe(0);
        });

        it('starts hidden and empty again when another webhook node is selected', () => {
            const runPanel = open();
            runFromEditor();
            start$.error(new Error('boom'));

            fixture.componentRef.setInput('node', { ...mapWebhookTriggerNodeToModel(DTO), id: 'other-node' });
            fixture.detectChanges();

            expect(terminals()).toBe(0);
            expect(runPanel.codeTestRun.logs()).toEqual([]);
        });

        it('stays under the code editor when the panel is expanded, in either pane', () => {
            open();
            runFromEditor();

            fixture.componentRef.setInput('isExpanded', true);
            fixture.detectChanges();
            expect(fixture.nativeElement.querySelector('.code-editor-column app-python-terminal')).not.toBeNull();
            expect(terminals()).toBe(1);

            (panel() as unknown as RunCodePanel).expandPane('payload');
            fixture.detectChanges();
            expect(
                fixture.nativeElement.querySelector('.form-fields .code-card-group app-python-terminal')
            ).not.toBeNull();
            expect(terminals()).toBe(1);
        });
    });
});

describe('WebhookTriggerNodePanelComponent and the Use permission on flows', () => {
    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;
    let toast: { info: ReturnType<typeof vi.fn>; warning: ReturnType<typeof vi.fn> };

    function open(flowActions: ActionCode[]): WebhookTriggerNodePanelComponent {
        toast = { info: vi.fn(), warning: vi.fn() };
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                { provide: ToastService, useValue: toast },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), namesForIds: () => [], getSecrets: vi.fn() },
                },
            ],
        });
        // Real panel template; the code editor is a real (empty, Monaco-free) component so its inputs can be read.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: { imports: [NgTemplateOutlet, CodeEditorComponent], schemas: [NO_ERRORS_SCHEMA] },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        grantPermissions({ [ResourceCode.Flows]: flowActions, [ResourceCode.Secrets]: [ActionCode.Use] });
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        fixture.componentRef.setInput('node', mapWebhookTriggerNodeToModel(DTO));
        fixture.componentRef.setInput('isExpanded', true);
        fixture.detectChanges();
        return fixture.componentInstance;
    }

    /** What the panel shell would render in its header from the panel's template. */
    function headerActionTags(panel: WebhookTriggerNodePanelComponent): string[] {
        const view = panel.headerActionsTemplate()!.createEmbeddedView({});
        view.detectChanges();
        return view.rootNodes
            .filter((rootNode): rootNode is Element => rootNode instanceof Element)
            .map((element) => element.tagName.toLowerCase());
    }

    function codeEditor(): CodeEditorComponent {
        return fixture.debugElement.query(By.directive(CodeEditorComponent)).componentInstance as CodeEditorComponent;
    }

    it('is read-only without Flows:Use: closing and Ctrl+S save nothing, saying why', () => {
        const panel = open(FLOW_ACTIONS_WITHOUT_USE);

        expect(panel.onSave()).toBeNull();
        expect(panel.onSaveSilently()).toBeNull();
        expect(panel.needsSave()).toBe(false);
        expect(toast.info).toHaveBeenCalledWith(TRIGGER_NODES_NEED_USE_MESSAGE);
    });

    it.each([
        { user: 'may update and run flows', flowActions: FLOW_ACTIONS_WITH_USE, offered: true },
        { user: 'may update but not run flows', flowActions: FLOW_ACTIONS_WITHOUT_USE, offered: false },
    ])(
        'for a user who $user, the code is editable and "Run with test payload" and "Run python code" offered: $offered',
        ({ flowActions, offered }) => {
            const panel = open(flowActions);

            expect(codeEditor().readOnly).toBe(!offered);
            expect(headerActionTags(panel).includes('app-run-test-payload-button')).toBe(offered);
            expect(codeEditor().actionIcon()).toBe(offered ? 'play-outline' : null);
        }
    );
});

describe('WebhookTriggerNodePanelComponent storage grant lock', () => {
    const ALL_FILES = [ActionCode.Read, ActionCode.Create, ActionCode.Update, ActionCode.Delete];
    const EVERYTHING: Partial<GetWebhookTriggerNodeRequest> = {
        storage_grant_read: true,
        storage_grant_write: true,
        storage_grant_delete: true,
    };
    const NOTHING: Partial<GetWebhookTriggerNodeRequest> = {
        storage_grant_read: false,
        storage_grant_write: false,
        storage_grant_delete: false,
    };

    /** `savedGrants` are what the backend holds; `grants` are the canvas node's. */
    function open(
        files: ActionCode[],
        grants: Partial<GetWebhookTriggerNodeRequest>,
        savedGrants: Partial<GetWebhookTriggerNodeRequest> = grants
    ): ComponentFixture<WebhookTriggerNodePanelComponent> {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ToastService, useValue: { warning: vi.fn() } },
                {
                    provide: PermissionsService,
                    useValue: {
                        can: (resource: ResourceCode, action: ActionCode) =>
                            resource === ResourceCode.Files ? files.includes(action) : true,
                        canAny: () => true,
                        canEditSecrets: () => true,
                        isActivePermissionsLoaded: () => true,
                    },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), namesForIds: () => [], getSecrets: vi.fn() },
                },
            ],
        });
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: { imports: [NgTemplateOutlet], schemas: [NO_ERRORS_SCHEMA] },
        });
        const fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        const canvasNode = mapWebhookTriggerNodeToModel({ ...DTO, ...grants });
        TestBed.inject(SavedFlowStateService).setSavedFlow({
            nodes: [{ ...mapWebhookTriggerNodeToModel({ ...DTO, ...savedGrants }), id: canvasNode.id }],
            connections: [],
        });
        fixture.componentRef.setInput('node', canvasNode);
        fixture.detectChanges();
        return fixture;
    }

    function hints(fixture: ComponentFixture<WebhookTriggerNodePanelComponent>): string[] {
        return fixture.debugElement
            .queryAll(By.css('app-hint-message'))
            .map((element) => (element.nativeElement.textContent ?? '').trim());
    }

    it('locks the whole panel when a ticked box needs a Files permission the user lacks', () => {
        const fixture = open([ActionCode.Read, ActionCode.Create, ActionCode.Update], EVERYTHING);

        expect(fixture.componentInstance.isReadOnly()).toBe(true);
        expect(fixture.componentInstance.form.disabled).toBe(true);
        expect(hints(fixture).join(' ')).toContain("Files: Delete, which you don't have");
    });

    it('stays locked, asking to save first, while the canvas boxes are unticked but the backend still holds them', () => {
        const fixture = open([ActionCode.Read, ActionCode.Create, ActionCode.Update], NOTHING, EVERYTHING);

        expect(fixture.componentInstance.isReadOnly()).toBe(true);
        expect(hints(fixture).join(' ')).toContain('Save your file access changes first');
    });

    it('still saves unticking Delete from a locked panel, and nothing else', () => {
        const fixture = open([ActionCode.Read, ActionCode.Create, ActionCode.Update], EVERYTHING);
        const before = fixture.componentInstance.node();

        fixture.componentInstance.form.get('storage_grants')!.setValue({ read: true, write: true, delete: false });
        const saved = fixture.componentInstance.onSave();

        expect(saved?.storageGrants).toEqual({ read: true, write: true, delete: false });
        expect(saved?.node_name).toBe(before.node_name);
        expect(saved?.data.python_code.code).toBe(before.data.python_code.code);
    });

    it("saves unticking Delete from a locked panel through the shell's Save", () => {
        const fixture = open([ActionCode.Read, ActionCode.Create, ActionCode.Update], EVERYTHING);
        const requestSaveNode = vi
            .spyOn(TestBed.inject(SidePanelService), 'requestSaveNode')
            .mockImplementation(() => undefined);

        fixture.componentInstance.form.get('storage_grants')!.setValue({ read: true, write: true, delete: false });
        fixture.componentInstance.onSaveClick();

        expect(requestSaveNode).toHaveBeenCalledTimes(1);
        const savedNode = requestSaveNode.mock.calls[0][0] as WebhookTriggerNodeModel;
        expect(savedNode.storageGrants).toEqual({ read: true, write: true, delete: false });
    });

    it('does not lock a node whose boxes are all unticked, whatever the role holds', () => {
        const fixture = open([], NOTHING);

        expect(fixture.componentInstance.isReadOnly()).toBe(false);
        expect(hints(fixture)).toEqual([]);
    });

    it('does not lock a user holding every permission behind the ticked boxes', () => {
        const fixture = open(ALL_FILES, EVERYTHING);

        expect(fixture.componentInstance.isReadOnly()).toBe(false);
        expect(hints(fixture)).toEqual([]);
    });
});

// jsdom has no ResizeObserver; the overflow directive behind <app-button> only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('WebhookTriggerNodePanelComponent old URL of its trigger', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const STOP_URL = '/api/webhook-triggers/7/stop-legacy-url/';
    const OLD_URL = 'https://epicstaff.example.com/webhooks/invoices';
    const UPGRADED_TRIGGER: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        legacy_url: OLD_URL,
        legacy_path_route: true,
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const STOPPED_TRIGGER: WebhookTriggerModel = { ...UPGRADED_TRIGGER, legacy_url: null, legacy_path_route: false };
    const OTHER_TRIGGER: WebhookTriggerModel = {
        ...UPGRADED_TRIGGER,
        id: 8,
        path: 'orders',
        live_url: 'https://epicstaff.example.com/webhooks/fedcba9876543210fedcba9876543210/orders',
        legacy_url: 'https://epicstaff.example.com/webhooks/orders',
    };

    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;
    let httpMock: HttpTestingController;
    let overlay: HTMLElement;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    /** `storageGrants` are ticked on the node as saved; `fileActions` are what the role holds on files. */
    function open(permissions: {
        flowActions: ActionCode[];
        webhookActions: ActionCode[];
        fileActions?: ActionCode[];
        storageGrants?: Partial<GetWebhookTriggerNodeRequest>;
    }): void {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: ToastService,
                    useValue: { info: vi.fn(), warning: vi.fn(), success: vi.fn(), error: vi.fn() },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), namesForIds: () => [], getSecrets: vi.fn() },
                },
            ],
        });
        // Real panel template with the real trigger card, which lists the triggers and resolves the node's.
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    CustomInputComponent,
                    StorageGrantsFieldComponent,
                    NgTemplateOutlet,
                    CodeEditorComponent,
                    WebhookLegacyUrlComponent,
                    WebhookTriggerCardComponent,
                ],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        grantPermissions({
            [ResourceCode.Flows]: permissions.flowActions,
            [ResourceCode.Webhooks]: permissions.webhookActions,
            [ResourceCode.Secrets]: [ActionCode.Use],
            [ResourceCode.Files]: permissions.fileActions ?? [],
        });
        httpMock = TestBed.inject(HttpTestingController);
        overlay = TestBed.inject(OverlayContainer).getContainerElement();
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        const node = mapWebhookTriggerNodeToModel({ ...DTO, webhook_trigger: 7, ...permissions.storageGrants });
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: [node], connections: [] });
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        answerTriggerList([UPGRADED_TRIGGER, OTHER_TRIGGER]);
    }

    /** The list the card's trigger field asks for, when it opens and again after the trigger changed. */
    function answerTriggerList(triggers: WebhookTriggerModel[]): void {
        httpMock.expectOne(LIST_URL).flush({ results: triggers });
        fixture.detectChanges();
    }

    function openAsEditor(): void {
        open({ flowActions: FLOW_ACTIONS_WITH_USE, webhookActions: [ActionCode.Read, ActionCode.Update] });
    }

    /** The trigger card reports the trigger it resolved again, as on a later reload of its list. */
    function selectTrigger(trigger: WebhookTriggerModel | null): void {
        fixture.debugElement.query(By.css('app-webhook-trigger-card')).triggerEventHandler('triggerChange', trigger);
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function oldUrlLine(): HTMLElement | null {
        return host().querySelector('.legacy-url');
    }

    function stopButton(): HTMLButtonElement | null {
        return (
            Array.from(host().querySelectorAll<HTMLButtonElement>('button')).find(
                (button) => button.textContent?.trim() === 'Stop old URL'
            ) ?? null
        );
    }

    function stopAndAnswer(choice: 'confirm' | 'cancel'): void {
        stopButton()!.click();
        fixture.detectChanges();
        overlay.querySelector<HTMLButtonElement>(`.${choice}-button`)!.click();
        fixture.detectChanges();
    }

    it('shows the old URL, copyable, under the trigger URL; a trigger without one shows neither line nor button', () => {
        openAsEditor();

        expect(host().textContent).toContain(UPGRADED_TRIGGER.live_url);
        expect(oldUrlLine()?.textContent).toContain('Old URL still active');
        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(oldUrlLine()?.querySelector('[aria-label="Copy old URL"]')).not.toBeNull();

        selectTrigger(STOPPED_TRIGGER);
        expect(oldUrlLine()).toBeNull();
        expect(stopButton()).toBeNull();
    });

    it('asks first, then stops the old URL and drops the line', () => {
        openAsEditor();

        stopAndAnswer('confirm');
        const request = httpMock.expectOne(STOP_URL);
        expect(request.request.method).toBe('POST');
        expect(request.request.body).toBeNull();
        request.flush(STOPPED_TRIGGER);
        fixture.detectChanges();
        expect(oldUrlLine()).toBeNull();
        answerTriggerList([STOPPED_TRIGGER, OTHER_TRIGGER]);

        expect(oldUrlLine()).toBeNull();
        expect(host().textContent).toContain(UPGRADED_TRIGGER.live_url);
    });

    it('sends nothing when the confirmation is cancelled', () => {
        openAsEditor();

        stopAndAnswer('cancel');

        httpMock.expectNone(STOP_URL);
        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
    });

    it('shows the server message and keeps the line when stopping fails', () => {
        openAsEditor();

        stopAndAnswer('confirm');
        httpMock.expectOne(STOP_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'not_found',
                        detail: 'No WebhookTrigger matches the given query.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 404, statusText: 'Not Found' }
        );
        fixture.detectChanges();

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(oldUrlLine()?.querySelector('[role="alert"]')?.textContent?.trim()).toBe(
            'No WebhookTrigger matches the given query.'
        );
    });

    it('keeps the line and adds no second message for a 403, which the app-wide 403 handling shows', () => {
        openAsEditor();

        stopAndAnswer('confirm');
        httpMock.expectOne(STOP_URL).flush(
            {
                type: 'client_error',
                errors: [
                    {
                        code: 'trigger_nodes_require_use_permission',
                        detail: 'Trigger nodes start flow runs, so editing them requires the Use permission on flows.',
                        attr: null,
                        context: null,
                    },
                ],
            },
            { status: 403, statusText: 'Forbidden' }
        );
        fixture.detectChanges();

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(oldUrlLine()?.querySelector('[role="alert"]')).toBeNull();
    });

    it.each([
        {
            user: 'cannot update webhook triggers',
            flowActions: FLOW_ACTIONS_WITH_USE,
            webhookActions: [ActionCode.Read],
        },
        {
            user: 'cannot run flows, so this trigger node is read-only',
            flowActions: FLOW_ACTIONS_WITHOUT_USE,
            webhookActions: [ActionCode.Read, ActionCode.Update],
        },
        {
            user: 'may only view the flow',
            flowActions: [ActionCode.Read],
            webhookActions: [ActionCode.Read, ActionCode.Update],
        },
    ])('shows the old URL but no Stop button to a user who $user', ({ flowActions, webhookActions }) => {
        open({ flowActions, webhookActions });

        expect(oldUrlLine()?.textContent).toContain(OLD_URL);
        expect(stopButton()).toBeNull();
    });

    it('drops the line when the select resolves the trigger again after a path rename ended the old URL', () => {
        openAsEditor();

        selectTrigger({ ...STOPPED_TRIGGER, path: 'invoices-v2' });

        expect(oldUrlLine()).toBeNull();
    });

    it('offers Stop to a user locked out of the node only by a storage grant, which is about files, not the trigger', () => {
        open({
            flowActions: FLOW_ACTIONS_WITH_USE,
            webhookActions: [ActionCode.Read, ActionCode.Update],
            fileActions: [ActionCode.Read, ActionCode.Create, ActionCode.Update],
            storageGrants: { storage_grant_read: true, storage_grant_write: true, storage_grant_delete: true },
        });

        expect(fixture.componentInstance.isReadOnly()).toBe(true);
        expect(stopButton()).not.toBeNull();
    });

    it('keeps the trigger picked meanwhile when a stop of the previous one is answered late', () => {
        openAsEditor();
        stopAndAnswer('confirm');
        const request = httpMock.expectOne(STOP_URL);

        fixture.componentInstance.form.get('webhook_trigger')!.setValue(OTHER_TRIGGER.id);
        fixture.detectChanges();
        request.flush(STOPPED_TRIGGER);
        fixture.detectChanges();
        answerTriggerList([STOPPED_TRIGGER, OTHER_TRIGGER]);

        expect(host().textContent).toContain(OTHER_TRIGGER.live_url);
        expect(host().textContent).not.toContain(UPGRADED_TRIGGER.live_url);
        expect(oldUrlLine()?.textContent).toContain(OTHER_TRIGGER.legacy_url);
    });

    it('lets the keyboard reach the trigger URL and the old URL, which scroll sideways when long', () => {
        openAsEditor();
        document.body.appendChild(fixture.nativeElement);

        for (const url of [UPGRADED_TRIGGER.live_url, OLD_URL]) {
            const line = Array.from(host().querySelectorAll<HTMLElement>('[role="group"]')).find(
                (element) => element.textContent?.trim() === url
            )!;
            line.focus();
            expect(document.activeElement).toBe(line);
        }
        (fixture.nativeElement as HTMLElement).remove();
    });

    it('moves the focus from the vanished Stop button to the copy button of the trigger URL', () => {
        openAsEditor();
        document.body.appendChild(fixture.nativeElement);

        stopButton()!.focus();
        stopAndAnswer('confirm');
        httpMock.expectOne(STOP_URL).flush(STOPPED_TRIGGER);
        // The answer arrives outside the zone: render it, then run the app's render pass, which moves the focus.
        fixture.detectChanges();
        TestBed.inject(ApplicationRef).tick();
        answerTriggerList([STOPPED_TRIGGER, OTHER_TRIGGER]);

        expect(oldUrlLine()).toBeNull();
        expect(document.activeElement?.getAttribute('aria-label')).toBe('Copy URL of invoices');
        (fixture.nativeElement as HTMLElement).remove();
    });
});

// The card's own behaviour (dot, URL, no-URL states, switch, refusals) is covered in webhook-trigger-card.component.spec.ts.
describe('WebhookTriggerNodePanelComponent trigger card', () => {
    const LIST_URL = '/api/webhook-triggers/';
    const TRIGGER_URL = '/api/webhook-triggers/7/';
    const ONLINE: WebhookTriggerModel = {
        id: 7,
        path: 'invoices',
        provider_type: 'direct',
        ngrok_config: null,
        live_url: 'https://epicstaff.example.com/webhooks/0123456789abcdef0123456789abcdef/invoices',
        auth: { kind: 'webhook', secret_tail: 'a1b2', secret_id: 3 },
        is_enabled: true,
    };
    const OFFLINE: WebhookTriggerModel = { ...ONLINE, is_enabled: false };

    let fixture: ComponentFixture<WebhookTriggerNodePanelComponent>;
    let httpMock: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        httpMock.verify();
        vi.unstubAllGlobals();
    });

    /** Opens the saved node linked to the trigger, which the card's trigger field lists and resolves. */
    function open(trigger: WebhookTriggerModel): void {
        TestBed.configureTestingModule({
            providers: [
                provideLoadedExecutionTimeoutLimits(),
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: ToastService,
                    useValue: { info: vi.fn(), warning: vi.fn(), success: vi.fn(), error: vi.fn() },
                },
                {
                    provide: SecretsStorageService,
                    useValue: { secrets: signal([]), namesForIds: () => [], getSecrets: vi.fn() },
                },
            ],
        });
        TestBed.overrideComponent(WebhookTriggerNodePanelComponent, {
            set: {
                imports: [
                    ReactiveFormsModule,
                    CustomInputComponent,
                    StorageGrantsFieldComponent,
                    NgTemplateOutlet,
                    CodeEditorComponent,
                    WebhookTriggerCardComponent,
                    WebhookLegacyUrlComponent,
                ],
                schemas: [NO_ERRORS_SCHEMA],
            },
        });
        TestBed.overrideComponent(CodeEditorComponent, { set: { template: '', imports: [] } });
        grantPermissions({
            [ResourceCode.Flows]: FLOW_ACTIONS_WITH_USE,
            [ResourceCode.Webhooks]: [ActionCode.Read, ActionCode.Update],
            [ResourceCode.Secrets]: [ActionCode.Use],
        });
        httpMock = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(WebhookTriggerNodePanelComponent);
        const node = mapWebhookTriggerNodeToModel({ ...DTO, webhook_trigger: trigger.id ?? null });
        TestBed.inject(SavedFlowStateService).setSavedFlow({ nodes: [node], connections: [] });
        fixture.componentRef.setInput('node', node);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [trigger] });
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function onlineSwitch(): HTMLInputElement {
        return host().querySelector<HTMLInputElement>('input[aria-label="invoices online"]')!;
    }

    it('shows the trigger the node links in the card, with its state, its URL to copy and its Online switch', () => {
        open(ONLINE);

        expect(host().querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('Online');
        expect(host().textContent).toContain(ONLINE.live_url);
        expect(host().querySelector('button[aria-label="Copy URL of invoices"]')).not.toBeNull();
        expect(onlineSwitch().checked).toBe(true);
    });

    it('takes the trigger online from the card without marking the flow as changed', () => {
        open(OFFLINE);

        onlineSwitch().click();
        fixture.detectChanges();
        const request = httpMock.expectOne(TRIGGER_URL);
        expect(request.request.body).toEqual({ is_enabled: true });
        request.flush(ONLINE);
        fixture.detectChanges();
        httpMock.expectOne(LIST_URL).flush({ results: [ONLINE] });
        fixture.detectChanges();

        expect(onlineSwitch().checked).toBe(true);
        expect(fixture.componentInstance.isDirty()).toBe(false);
        expect(fixture.componentInstance.form.value.webhook_trigger).toBe(7);
    });
});
