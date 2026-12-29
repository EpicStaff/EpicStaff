import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { HttpErrorResponse, provideHttpClient, withInterceptors } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { CUSTOM_ELEMENTS_SCHEMA, EnvironmentProviders, Provider } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, JsonEditorComponent } from '@shared/components';
import {
    ActionCode,
    CreatePythonCodeToolPayload,
    GetExecutionTimeoutLimitsResponse,
    GetPythonCodeToolRequest,
    ResourceCode,
} from '@shared/models';
import { ExecutionTimeoutLimitsApiService, SecretsStorageService } from '@shared/services';
import { of, Subject, throwError } from 'rxjs';

import { forbiddenInterceptor } from '../../../../core/interceptors/forbidden.interceptor';
import { CustomToolsService } from '../../../../features/tools/services/custom-tools/custom-tools.service';
import { ToolsEventsService } from '../../../../features/tools/services/tools-events.service';
import { CurrentUserRefreshService } from '../../../../services/auth/current-user-refresh.service';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import {
    executionTimeoutLimitsResponse,
    provideLoadedExecutionTimeoutLimits,
    TEST_EXECUTION_TIMEOUT_LIMITS,
} from '../../../../shared/services/execution-timeout-limits/execution-timeout-limits.testing';
import { entityRefusalEnvelope, errorEnvelope } from '../../../../shared/testing/error-envelope.testing';
import { NodeSecretsFieldComponent } from '../../../../visual-programming/components/node-secrets-field/node-secrets-field.component';
import { CodeEditorComponent } from '../code-editor/code-editor.component';
import { ParametersTableViewComponent } from './components/parameters-table-view/parameters-table-view.component';
import { CreateCustomToolDialogComponent } from './create-custom-tool-dialog.component';

const STORED_TOOL: GetPythonCodeToolRequest = {
    id: 7,
    python_code: {
        id: 70,
        code: 'def main():\n    return 1\n',
        entrypoint: 'main',
        secrets: [],
        execution_timeout: 300,
    },
    name: 'Fetch orders',
    description: 'Fetches the latest orders',
    args_schema: { title: 'ArgsSchema', type: 'object', properties: {} },
    built_in: false,
    variables: [],
    labels: [],
    built_in_labels: [],
    created_at: '2026-09-15T08:00:00Z',
    updated_at: '2026-10-01T09:30:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

// jsdom has no ResizeObserver; the variables breadcrumb only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface CustomToolsFake {
    getPythonCodeTools: ReturnType<typeof vi.fn>;
    getPythonCodeToolById: ReturnType<typeof vi.fn>;
    createPythonCodeToolV2: ReturnType<typeof vi.fn>;
    updatePythonCodeToolV2: ReturnType<typeof vi.fn>;
    copyPythonCodeTool: ReturnType<typeof vi.fn>;
}

interface ToastFake {
    success: ReturnType<typeof vi.fn>;
    error: ReturnType<typeof vi.fn>;
    warning: ReturnType<typeof vi.fn>;
}

interface OpenedDialog {
    fixture: ComponentFixture<CreateCustomToolDialogComponent>;
    customTools: CustomToolsFake;
    toast: ToastFake;
}

function openDialog(
    selectedTool: GetPythonCodeToolRequest | null,
    canUseSecrets = true,
    limitsProviders: (Provider | EnvironmentProviders)[] = [provideLoadedExecutionTimeoutLimits()],
    // a Subject stands for a detail that has not answered yet
    codeEditLockedReason: string | null | Subject<GetPythonCodeToolRequest> = null,
    // added last, so they replace the fakes above (e.g. the real CustomToolsService)
    extraProviders: (Provider | EnvironmentProviders)[] = []
): OpenedDialog {
    const customTools: CustomToolsFake = {
        getPythonCodeTools: vi.fn().mockReturnValue(of([])),
        // The detail is the only response that says why the code is locked.
        getPythonCodeToolById: vi
            .fn()
            .mockReturnValue(
                codeEditLockedReason instanceof Subject
                    ? codeEditLockedReason
                    : of({ ...STORED_TOOL, ...selectedTool, code_edit_locked_reason: codeEditLockedReason })
            ),
        createPythonCodeToolV2: vi.fn().mockReturnValue(of(STORED_TOOL)),
        updatePythonCodeToolV2: vi.fn().mockReturnValue(of(STORED_TOOL)),
        copyPythonCodeTool: vi.fn().mockReturnValue(of({ ...STORED_TOOL, id: 8, name: 'Fetch orders (copy)' })),
    };
    const toast: ToastFake = { success: vi.fn(), error: vi.fn(), warning: vi.fn() };
    TestBed.configureTestingModule({
        imports: [CreateCustomToolDialogComponent],
        providers: [
            ...limitsProviders,
            {
                provide: DialogRef,
                useValue: createFakeDialogRef(),
            },
            { provide: DIALOG_DATA, useValue: selectedTool ? { selectedTool } : null },
            { provide: CustomToolsService, useValue: customTools },
            { provide: ToastService, useValue: toast },
            { provide: ConfirmationDialogService, useValue: { confirm: vi.fn() } },
            { provide: ToolsEventsService, useValue: { emitCustomToolCreated: vi.fn() } },
            {
                provide: SecretsStorageService,
                useValue: { getSecrets: () => of([]), namesForIds: () => [], canUseSecret: () => canUseSecrets },
            },
            {
                provide: PermissionsService,
                useValue: {
                    can: (resource: ResourceCode) => resource !== ResourceCode.Secrets || canUseSecrets,
                    canAny: () => true,
                },
            },
            ...extraProviders,
        ],
    });
    // The editors run Monaco, which does not run in jsdom; none of them plays a part here.
    TestBed.overrideComponent(CreateCustomToolDialogComponent, {
        remove: {
            imports: [
                CodeEditorComponent,
                JsonEditorComponent,
                ParametersTableViewComponent,
                NodeSecretsFieldComponent,
            ],
        },
        add: { schemas: [CUSTOM_ELEMENTS_SCHEMA] },
    });
    const fixture = TestBed.createComponent(CreateCustomToolDialogComponent);
    fixture.detectChanges();
    return { fixture, customTools, toast };
}

function dialogElement(fixture: ComponentFixture<CreateCustomToolDialogComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

function headerButton(fixture: ComponentFixture<CreateCustomToolDialogComponent>, label: string): HTMLButtonElement {
    return Array.from(dialogElement(fixture).querySelectorAll<HTMLButtonElement>('header app-button button')).find(
        (button) => button.textContent?.includes(label)
    )!;
}

/** Cancel, Esc and the backdrop: every way to leave the dialog without saving. */
const DISMISSALS: [string, (fixture: ComponentFixture<CreateCustomToolDialogComponent>) => void][] = [
    ['Cancel', (fixture) => clickCancel(fixture)],
    [
        'Escape',
        () =>
            (TestBed.inject(DialogRef) as unknown as FakeDialogRef).keydownEvents.next(
                new KeyboardEvent('keydown', { key: 'Escape', cancelable: true })
            ),
    ],
    [
        'a backdrop click',
        () => (TestBed.inject(DialogRef) as unknown as FakeDialogRef).backdropClick.next(new MouseEvent('click')),
    ],
];

function clickSave(fixture: ComponentFixture<CreateCustomToolDialogComponent>): void {
    dialogElement(fixture).querySelector<HTMLButtonElement>('[data-test="custom-tool-dialog-save-button"]')!.click();
    fixture.detectChanges();
}

function clickCancel(fixture: ComponentFixture<CreateCustomToolDialogComponent>): void {
    headerButton(fixture, 'Cancel').click();
    fixture.detectChanges();
}

function typeInto(fixture: ComponentFixture<CreateCustomToolDialogComponent>, selector: string, text: string): void {
    const field = dialogElement(fixture).querySelector<HTMLInputElement | HTMLTextAreaElement>(selector)!;
    field.value = text;
    field.dispatchEvent(new Event('input'));
    fixture.detectChanges();
}

function sentPayload(spy: ReturnType<typeof vi.fn>): CreatePythonCodeToolPayload {
    // createPythonCodeToolV2(payload) and updatePythonCodeToolV2(toolId, payload, options): find the payload.
    return spy.mock.calls
        .at(-1)!
        .find(
            (arg: unknown) => typeof arg === 'object' && arg !== null && 'python_code' in arg
        ) as CreatePythonCodeToolPayload;
}

function timeoutInput(fixture: ComponentFixture<CreateCustomToolDialogComponent>): HTMLInputElement | null {
    return dialogElement(fixture).querySelector('app-execution-timeout-field input');
}

/** The 409 the backend sends when a tool change leaves connections without a required setting. */
function brokenConnectionsRefusal(brokenConnections: unknown[]): unknown {
    return {
        type: 'client_error',
        errors: [
            {
                code: 'tool_update_breaks_connections',
                detail: 'This change makes a setting required that some connections do not set.',
                attr: null,
                context: { broken_connections: brokenConnections },
            },
        ],
    };
}

describe('CreateCustomToolDialogComponent', () => {
    const TOOL_READING_SECRET: GetPythonCodeToolRequest = {
        ...STORED_TOOL,
        python_code: { ...STORED_TOOL.python_code, venv_id: null, secrets: [{ id: 4, name: 'API_TOKEN' }] },
    };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function typeTimeout(fixture: ComponentFixture<CreateCustomToolDialogComponent>, text: string): void {
        typeInto(fixture, 'app-execution-timeout-field input', text);
    }

    it('asks before discarding an edited timeout, and sends it on save', () => {
        const { fixture, customTools } = openDialog(STORED_TOOL);
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        confirm.mockReturnValue(of(false));

        typeTimeout(fixture, '00:15:00');
        clickCancel(fixture);

        expect(confirm).toHaveBeenCalledOnce();
        expect(dialogRef.close).not.toHaveBeenCalled();

        clickSave(fixture);

        expect(sentPayload(customTools.updatePythonCodeToolV2).python_code.execution_timeout).toBe(900);
    });

    it.each(DISMISSALS)('asks on %s after a change and closes on yes', (_case, dismiss) => {
        const { fixture } = openDialog(STORED_TOOL);
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        confirm.mockReturnValue(of(true));
        typeTimeout(fixture, '00:15:00');

        dismiss(fixture);

        expect(confirm).toHaveBeenCalledOnce();
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });

    it.each(DISMISSALS)('neither asks nor closes on %s while a save is in flight', (_case, dismiss) => {
        const { fixture, customTools } = openDialog(STORED_TOOL);
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        customTools.updatePythonCodeToolV2.mockReturnValue(new Subject());
        typeTimeout(fixture, '00:15:00');
        clickSave(fixture);

        dismiss(fixture);

        expect(confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('refuses to save a timeout below the minimum', () => {
        const { fixture, customTools, toast } = openDialog(STORED_TOOL);

        typeTimeout(fixture, '00:00:03');
        clickSave(fixture);

        expect(customTools.updatePythonCodeToolV2).not.toHaveBeenCalled();
        expect(toast.warning).toHaveBeenCalledExactlyOnceWith(
            expect.stringMatching(new RegExp(`\\b${TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds}\\b`))
        );
    });

    it('saves again with confirmation when the user accepts breaking surface connections', () => {
        const { fixture, customTools } = openDialog(STORED_TOOL);
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        confirm.mockReturnValueOnce(of(true));
        customTools.updatePythonCodeToolV2.mockReturnValueOnce(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: brokenConnectionsRefusal([
                            {
                                surface: 'Shared',
                                flow: null,
                                node: null,
                                connection: 'production',
                                missing_settings: ['token'],
                            },
                        ]),
                    })
            )
        );

        clickSave(fixture);

        expect(confirm).toHaveBeenCalledOnce();
        expect(customTools.updatePythonCodeToolV2).toHaveBeenCalledTimes(2);
        expect(customTools.updatePythonCodeToolV2.mock.calls[1][2]).toEqual({ confirmBrokenConnections: true });
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalled();
    });

    it('locks the code, venv and copy of code that reads secrets for a user without Secrets:Use', () => {
        const { fixture, customTools } = openDialog(TOOL_READING_SECRET, false);
        const element = dialogElement(fixture);

        headerButton(fixture, 'Make Copy').click();

        expect((element.querySelector('app-code-editor') as HTMLElement & { readOnly: boolean }).readOnly).toBe(true);
        expect(element.querySelector('app-select .selector__readonly-value')).not.toBeNull();
        expect(customTools.copyPythonCodeTool).not.toHaveBeenCalled();
        expect(element.querySelector<HTMLInputElement>('app-custom-input input')!.disabled).toBe(false);
    });

    it('sends locked variables back exactly as loaded when the rest of the tool is saved', () => {
        // Stored without the fields the table adds when it writes a parameter back.
        const variables = [{ name: 'limit', type: 'integer' }];
        const { fixture, customTools } = openDialog({ ...TOOL_READING_SECRET, variables }, false);
        typeInto(fixture, 'app-textarea textarea', 'Fetches the latest orders, newest first');

        clickSave(fixture);

        expect(sentPayload(customTools.updatePythonCodeToolV2).variables).toEqual(variables);
    });

    it('leaves the timeout out of a new tool, so the backend applies its own default', () => {
        const { fixture, customTools } = openDialog(null);
        typeInto(fixture, 'app-custom-input input', 'New tool');
        typeInto(fixture, 'app-textarea textarea', 'Does things');

        clickSave(fixture);

        expect(customTools.createPythonCodeToolV2).toHaveBeenCalledOnce();
        expect(sentPayload(customTools.createPythonCodeToolV2).python_code).not.toHaveProperty('execution_timeout');
    });

    it('keeps the stored timeout on save when the limits cannot be loaded', () => {
        const { fixture, customTools } = openDialog(STORED_TOOL, true, [
            {
                provide: ExecutionTimeoutLimitsApiService,
                useValue: { getExecutionTimeoutLimits: () => throwError(() => new Error('offline')) },
            },
        ]);

        expect(timeoutInput(fixture)).toBeNull();

        clickSave(fixture);

        expect(sentPayload(customTools.updatePythonCodeToolV2).python_code.execution_timeout).toBe(300);
    });

    it('copies a built-in tool whose stored timeout is below the minimum as it is', () => {
        const { fixture, customTools, toast } = openDialog({
            ...STORED_TOOL,
            built_in: true,
            python_code: {
                ...STORED_TOOL.python_code,
                execution_timeout: TEST_EXECUTION_TIMEOUT_LIMITS.minSeconds - 2,
            },
        });

        headerButton(fixture, 'Create Editable Copy').click();

        expect(toast.warning).not.toHaveBeenCalled();
        expect(customTools.copyPythonCodeTool).toHaveBeenCalledExactlyOnceWith(STORED_TOOL.id);
    });

    it.each([
        ['an existing tool', STORED_TOOL, '00:05:00'],
        ['a new tool', null, '00:02:00'],
    ])('closes %s without asking when the limits arrive after the dialog opened', (_case, tool, shown) => {
        const limits = new Subject<GetExecutionTimeoutLimitsResponse>();
        const { fixture } = openDialog(tool, true, [
            { provide: ExecutionTimeoutLimitsApiService, useValue: { getExecutionTimeoutLimits: () => limits } },
        ]);
        limits.next(executionTimeoutLimitsResponse(TEST_EXECUTION_TIMEOUT_LIMITS));
        limits.complete();
        fixture.detectChanges();
        const dialogRef = TestBed.inject(DialogRef) as unknown as FakeDialogRef;
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;

        expect(timeoutInput(fixture)?.value).toBe(shown);
        clickCancel(fixture);

        expect(confirm).not.toHaveBeenCalled();
        expect(dialogRef.close).toHaveBeenCalledOnce();
    });

    it('tells a refusal for file access the user lacks once, through the app 403 handling', () => {
        const message = "Can't edit 'Fetch orders': it runs with file access you don't have";
        const { fixture, toast } = openDialog(STORED_TOOL, true, undefined, null, [
            // the real service and the app's 403 handling, so a refusal is told once, whoever tells it
            { provide: CustomToolsService, useClass: CustomToolsService },
            provideHttpClient(withInterceptors([forbiddenInterceptor])),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            { provide: CurrentUserRefreshService, useValue: { handleForbidden: vi.fn() } },
        ]);

        fixture.componentInstance.submit();
        fixture.detectChanges();
        TestBed.inject(HttpTestingController)
            .expectOne({ method: 'PUT', url: '/api/python-code-tool/7/' })
            .flush(
                entityRefusalEnvelope(message, {
                    denied_entities: [{ entity_type: 'file', id: 3, name: 'report.csv', action: 'delete' }],
                }),
                { status: 403, statusText: '' }
            );
        fixture.detectChanges();

        expect(toast.error).toHaveBeenCalledExactlyOnceWith(`${message} Not allowed: File "report.csv".`);
        expect(dialogElement(fixture).querySelector('app-error-banner')?.textContent?.trim()).toBe('');
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it('keeps the dialog open and saves nothing when the user declines to break connections', () => {
        const { fixture, customTools } = openDialog(STORED_TOOL);
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        confirm.mockReturnValueOnce(of(false));
        customTools.updatePythonCodeToolV2.mockReturnValueOnce(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: brokenConnectionsRefusal([]),
                    })
            )
        );

        clickSave(fixture);

        expect(customTools.updatePythonCodeToolV2).toHaveBeenCalledOnce();
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
    });

    it.each([
        ['to a user with Secrets:Use', TOOL_READING_SECRET, true],
        ['when the code reads no secret', STORED_TOOL, false],
    ])('leaves the code, venv and copy open %s', (_case, tool, canUseSecrets) => {
        const { fixture, customTools } = openDialog(tool, canUseSecrets);
        const element = dialogElement(fixture);

        headerButton(fixture, 'Make Copy').click();

        expect((element.querySelector('app-code-editor') as HTMLElement & { readOnly: boolean }).readOnly).toBe(false);
        expect(element.querySelector('app-select .selector__readonly-value')).toBeNull();
        expect(customTools.copyPythonCodeTool).toHaveBeenCalledOnce();
    });

    it.each([
        ['does not copy a built-in tool on Enter for a user without Secrets:Use', false, 0],
        ['copies a built-in tool on Enter for a user with Secrets:Use', true, 1],
    ])('%s', (_case, canUseSecrets, copies) => {
        const { customTools } = openDialog({ ...TOOL_READING_SECRET, built_in: true }, canUseSecrets);
        const keydownEvents = TestBed.inject(DialogRef).keydownEvents as Subject<KeyboardEvent>;

        keydownEvents.next(new KeyboardEvent('keydown', { key: 'Enter', cancelable: true }));

        expect(customTools.copyPythonCodeTool).toHaveBeenCalledTimes(copies);
    });

    it.each([
        ['locks the variables for a user without Secrets:Use', false, true],
        ['leaves the variables editable for a user with Secrets:Use', true, false],
    ])('%s', (_case, canUseSecrets, locked) => {
        const { fixture } = openDialog(TOOL_READING_SECRET, canUseSecrets);

        expect(
            (dialogElement(fixture).querySelector('app-parameters-table-view') as HTMLElement & { readOnly: boolean })
                .readOnly
        ).toBe(locked);
    });
});

describe('CreateCustomToolDialogComponent code locked by file access', () => {
    const REASON = "Can't edit 'Fetch orders': it runs with file access you don't have";

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function codeEditorIsReadOnly(fixture: ComponentFixture<CreateCustomToolDialogComponent>): boolean {
        return (dialogElement(fixture).querySelector('app-code-editor') as HTMLElement & { readOnly: boolean })
            .readOnly;
    }

    function venvIsReadOnly(fixture: ComponentFixture<CreateCustomToolDialogComponent>): boolean {
        return dialogElement(fixture).querySelector('app-select .selector__readonly-value') !== null;
    }

    it('shows the reason and locks the code and venv, leaving the name editable', () => {
        const { fixture } = openDialog(STORED_TOOL, true, undefined, REASON);
        fixture.componentInstance.togglePythonSection();
        fixture.detectChanges();

        expect(
            Array.from(dialogElement(fixture).querySelectorAll('app-hint-message'), (hint) => hint.textContent?.trim())
        ).toEqual([REASON]);
        expect(codeEditorIsReadOnly(fixture)).toBe(true);
        expect(venvIsReadOnly(fixture)).toBe(true);
        expect(dialogElement(fixture).querySelector<HTMLInputElement>('app-custom-input input')!.disabled).toBe(false);
    });

    // Any tool that is not built-in may run with file access its surfaces grant; only its detail says whether it does.
    it.each<[string, (detail: Subject<GetPythonCodeToolRequest>) => void]>([
        ['answers with no reason', (detail) => detail.next({ ...STORED_TOOL, code_edit_locked_reason: null })],
        ['cannot be loaded', (detail) => detail.error(new HttpErrorResponse({ status: 500 }))],
    ])('keeps the code and venv read-only until the detail answers, and unlocks when it %s', (_case, answer) => {
        const detail = new Subject<GetPythonCodeToolRequest>();
        const { fixture } = openDialog(STORED_TOOL, true, undefined, detail);
        fixture.componentInstance.togglePythonSection();
        fixture.detectChanges();

        expect(codeEditorIsReadOnly(fixture)).toBe(true);
        expect(venvIsReadOnly(fixture)).toBe(true);

        answer(detail);
        detail.complete();
        fixture.detectChanges();

        expect(codeEditorIsReadOnly(fixture)).toBe(false);
        expect(venvIsReadOnly(fixture)).toBe(false);
    });
});

describe('CreateCustomToolDialogComponent name, description and variables locked by file access', () => {
    const REASON = "Can't edit 'Fetch orders': it runs with file access you don't have";
    // Stored in a shape the table would rewrite on save: keys in another order and one the table drops.
    const LOADED_VARIABLES = [
        {
            type: 'string',
            name: 'path',
            input_type: 'agent_input',
            description: 'The CSV file to parse',
            required: true,
            default_value: null,
            ui_collapsed: true,
        },
    ];
    // Its code is not locked (the detail gives no code reason); what the model is told about it can be.
    const TOOL = { ...STORED_TOOL, variables: LOADED_VARIABLES };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        vi.unstubAllGlobals();
        localStorage.removeItem('tools:parametersTableMode');
    });

    /** Opens the tool, then answers its detail; only the detail says why the fields are locked. */
    function openWithDetail(lockedReason: string | null, tableMode = true): ReturnType<typeof openDialog> {
        localStorage.setItem('tools:parametersTableMode', String(tableMode));
        const detail = new Subject<GetPythonCodeToolRequest>();
        const opened = openDialog(TOOL, true, undefined, detail);
        const answer = { ...TOOL, code_edit_locked_reason: null, model_facing_fields_locked_reason: lockedReason };
        detail.next(answer);
        detail.complete();
        opened.fixture.detectChanges();
        return opened;
    }

    function canType(field: HTMLInputElement | HTMLTextAreaElement | null): boolean {
        return field !== null && !field.disabled && !field.readOnly;
    }

    function nameCanBeTyped(fixture: ComponentFixture<CreateCustomToolDialogComponent>): boolean {
        return canType(dialogElement(fixture).querySelector('[data-test="custom-tool-name-input"] input'));
    }

    function descriptionCanBeTyped(fixture: ComponentFixture<CreateCustomToolDialogComponent>): boolean {
        return canType(dialogElement(fixture).querySelector('[data-test="custom-tool-description-input"] textarea'));
    }

    function variablesAreReadOnly(fixture: ComponentFixture<CreateCustomToolDialogComponent>): boolean {
        const element = dialogElement(fixture);
        const table = element.querySelector('app-parameters-table-view') as
            | (HTMLElement & { readOnly: boolean })
            | null;
        if (table) return table.readOnly;
        const json = element.querySelector('app-json-editor') as HTMLElement & {
            editorOptions: { readOnly?: boolean };
        };
        return json.editorOptions.readOnly === true;
    }

    it.each([
        ['table', true],
        ['JSON', false],
    ])(
        'shows the reason and makes the name, description and variables (%s mode) read-only, leaving the code free',
        (_mode, tableMode) => {
            const { fixture } = openWithDetail(REASON, tableMode);
            const element = dialogElement(fixture);

            expect(element.textContent).toContain(REASON);
            expect(nameCanBeTyped(fixture)).toBe(false);
            expect(descriptionCanBeTyped(fixture)).toBe(false);
            expect(variablesAreReadOnly(fixture)).toBe(true);
            expect((element.querySelector('app-code-editor') as HTMLElement & { readOnly: boolean }).readOnly).toBe(
                false
            );
            expect(element.querySelector('app-select .selector__readonly-value')).toBeNull();
        }
    );

    it('sends the variables exactly as loaded and the name and description unchanged', () => {
        const { fixture, customTools } = openWithDetail(REASON);

        clickSave(fixture);

        const payload = sentPayload(customTools.updatePythonCodeToolV2);
        expect(payload.variables).toEqual(LOADED_VARIABLES);
        expect(payload.name).toBe(STORED_TOOL.name);
        expect(payload.description).toBe(STORED_TOOL.description);
    });

    it('keeps the name, description and variables read-only while the detail is loading, and unlocks if it fails', () => {
        localStorage.setItem('tools:parametersTableMode', 'true');
        const detail = new Subject<GetPythonCodeToolRequest>();
        const { fixture } = openDialog(TOOL, true, undefined, detail);

        const whileLoading = [nameCanBeTyped(fixture), descriptionCanBeTyped(fixture), variablesAreReadOnly(fixture)];
        detail.error(new HttpErrorResponse({ status: 500 }));
        fixture.detectChanges();

        expect(whileLoading).toEqual([false, false, true]);
        expect(nameCanBeTyped(fixture)).toBe(true);
        expect(descriptionCanBeTyped(fixture)).toBe(true);
        expect(variablesAreReadOnly(fixture)).toBe(false);
    });

    it('leaves the name, description and variables editable when nothing locks them', () => {
        const { fixture } = openWithDetail(null);

        expect(nameCanBeTyped(fixture)).toBe(true);
        expect(descriptionCanBeTyped(fixture)).toBe(true);
        expect(variablesAreReadOnly(fixture)).toBe(false);
    });
});

describe('CreateCustomToolDialogComponent per-item rules', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // The secrets offered are the ones the user may use, each judged on its own; the role's Secrets:Use decides nothing.
    it.each<[string, ActionCode[] | undefined, boolean, boolean]>([
        ['a tool that allows Edit, to a role without Secrets:Use', [ActionCode.Read, ActionCode.Update], false, true],
        ['a tool that allows only View, to a role with every permission', [ActionCode.Read], true, false],
        ['a tool loaded without its actions: the role decides', undefined, true, true],
    ])('lets the user pick secrets and save on %s', (_case, entityActions, roleCan, editable) => {
        const { fixture } = openDialog({ ...STORED_TOOL, entity_actions_allowed: entityActions }, roleCan);
        const element = dialogElement(fixture);

        // Angular sets the `readonly` binding as the `readOnly` property.
        expect((element.querySelector('app-node-secrets-field') as HTMLElement & { readOnly: boolean }).readOnly).toBe(
            !editable
        );
        expect(element.querySelector('[data-test="custom-tool-dialog-save-button"]') !== null).toBe(editable);
    });

    it('asks once for a 409 whose broken connections are all in places the user cannot see', () => {
        const { fixture, customTools } = openDialog(STORED_TOOL);
        const confirm = TestBed.inject(ConfirmationDialogService).confirm as ReturnType<typeof vi.fn>;
        confirm.mockReturnValueOnce(of(true));
        customTools.updatePythonCodeToolV2.mockReturnValueOnce(
            throwError(
                () =>
                    new HttpErrorResponse({
                        status: 409,
                        error: errorEnvelope('tool_update_breaks_connections', 'Refused.', {
                            broken_connections: [],
                            has_hidden_broken_connections: true,
                        }),
                    })
            )
        );

        clickSave(fixture);

        expect(confirm).toHaveBeenCalledOnce();
        const message: string = confirm.mock.calls[0][0].message;
        expect(message).toContain("you don't have access to");
        expect(message).not.toMatch(/\d/);
        expect(customTools.updatePythonCodeToolV2.mock.calls[1][2]).toEqual({ confirmBrokenConnections: true });
    });
});
