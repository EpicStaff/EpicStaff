// Pins the "Save as flow" dialog of an example: what it sends (only the choices the user changed, "Use Default" when
// the defaults are usable, the knowledge pick), when Save is refused (no model, no index, no access), what a failed
// save keeps, and where a saved flow lands.
// Component layer: the dialog opened with its slug, as the card and the canvas header open it; the backend played by
// HttpTestingController.
import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { FullLLMConfig, FullLLMConfigService } from '@shared/services';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastMessage, ToastService } from '../../../../services/notifications';
import { SaveExampleAsFlowDialogComponent } from './save-example-as-flow-dialog.component';

const DETAIL_URL = '/api/example-flows/triage/';
const SAVE_OPTIONS_URL = '/api/example-flows/triage/save-options/';
const SAVE_URL = '/api/example-flows/triage/save-as-flow/';

const RESEARCHER_SLOT = 'agent:11';
const WRITER_SLOT = 'agent:12';
const ROUTER_SLOT = 'cdt:3f0c1a52-6a1e-4b8e-9a51-0c2b7f1d9e01';
const DOCS_SLOT = 'knowledge:9d2e4b7a-1c3f-4e5a-8b6d-2f7a0c9e1b44';

/** An example with two agents, a Classification Decision Table and a Knowledge Retriever on a Graph RAG. */
const EXAMPLE = {
    slug: 'triage',
    name: 'Triage',
    description: 'Sorts the support inbox.',
    label_ids: [],
    order: 0,
    has_trigger_nodes: false,
    flow: { nodes: [], edge_list: [] },
    agents: [
        { key: RESEARCHER_SLOT, name: 'Researcher', description: 'Finds the facts.', instructions: [], tool_names: [] },
        { key: WRITER_SLOT, name: 'Writer', description: 'Drafts the reply.', instructions: [], tool_names: [] },
    ],
    requirements: {
        llm_slots: [
            { key: RESEARCHER_SLOT, kind: 'agent', label: 'Researcher' },
            { key: WRITER_SLOT, kind: 'agent', label: 'Writer' },
            { key: ROUTER_SLOT, kind: 'cdt', label: 'Route the ticket' },
        ],
        knowledge_slots: [{ key: DOCS_SLOT, label: 'Product docs search', rag_type: 'graph' }],
        has_trigger_nodes: false,
    },
};

const HELP_CENTER_INDEX = {
    collection_id: 7,
    collection_name: 'Help center',
    rag_id: 70,
    embedder_name: 'text-embedding-3-small',
};

interface SaveOptions {
    llm_config_ids: number[];
    default_llm_config_ids: { agent: number | null; cdt: number | null };
    knowledge: Record<string, (typeof HELP_CENTER_INDEX)[]>;
}

/** Three usable models, a usable default for both roles, and one completed Graph RAG index for the knowledge slot. */
function saveOptions(overrides: Partial<SaveOptions> = {}): SaveOptions {
    return {
        llm_config_ids: [1, 2, 3],
        default_llm_config_ids: { agent: 1, cdt: 1 },
        knowledge: { [DOCS_SLOT]: [HELP_CENTER_INDEX] },
        ...overrides,
    };
}

function config(id: number, modelName: string): FullLLMConfig {
    return { id, custom_name: '', modelDetails: { name: modelName }, providerDetails: null } as FullLLMConfig;
}

/** The organization's AI models the picker draws; `save-options` decides which of them are offered. */
const CONFIGS = [config(1, 'gpt-primary'), config(2, 'claude-backup'), config(3, 'gemini-extra')];

const DOCS_PICK = { [DOCS_SLOT]: { collection_id: 7, rag_id: 70 } };

/** An error body as every API endpoint sends it: one error in the project's envelope. */
function errorEnvelope(type: string, code: string, detail: string, attr: string | null = null): object {
    return { type, errors: [{ code, detail, attr, context: null }] };
}

@Component({ template: '' })
class StandInComponent {}

// jsdom has no ResizeObserver; the buttons' overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

let fixture: ComponentFixture<SaveExampleAsFlowDialogComponent>;
let http: HttpTestingController;

type Answer = { body: object; status?: number; statusText?: string };

/** Opens the dialog for the example "triage" and answers its loads: the example, then `options`. */
async function openDialog(options: Answer = { body: saveOptions() }): Promise<void> {
    vi.stubGlobal('ResizeObserver', ResizeObserverStub);
    TestBed.configureTestingModule({
        providers: [
            provideRouter([{ path: 'flows/:id', component: StandInComponent }]),
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            {
                provide: FullLLMConfigService,
                useValue: { fullLLMConfigs: signal(CONFIGS), getFullLLMConfigs: () => of(CONFIGS) },
            },
            { provide: DIALOG_DATA, useValue: { slug: 'triage' } },
            {
                provide: DialogRef,
                useValue: {
                    close: vi.fn(),
                    keydownEvents: new Subject<KeyboardEvent>(),
                    backdropClick: new Subject<MouseEvent>(),
                    closed: new Subject<unknown>(),
                },
            },
        ],
    });
    TestBed.inject(PermissionsService).setActivePermissions({
        org_id: 1,
        is_superadmin: false,
        role: null,
        permissions: '*',
    });
    http = TestBed.inject(HttpTestingController);
    fixture = TestBed.createComponent(SaveExampleAsFlowDialogComponent);
    (await nextRequest('GET', DETAIL_URL)).flush(EXAMPLE);
    answer(await nextRequest('GET', SAVE_OPTIONS_URL), options);
    await settle();
}

function answer(request: TestRequest, { body, status = 200, statusText = 'OK' }: Answer): void {
    request.flush(body, { status, statusText });
}

async function nextRequest(method: string, url: string): Promise<TestRequest> {
    return vi.waitFor(() => {
        fixture.detectChanges();
        return http.expectOne({ method, url });
    });
}

/** Lets responses land and renders; the label picker's own load gets the org's (empty) label list. */
async function settle(): Promise<void> {
    for (const request of http.match((candidate) => candidate.url === '/api/labels/')) {
        request.flush({ count: 0, next: null, previous: null, results: [] });
    }
    fixture.detectChanges();
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();
}

const host = (): HTMLElement => fixture.nativeElement as HTMLElement;
const overlay = (): HTMLElement => TestBed.inject(OverlayContainer).getContainerElement();

function controlsLabelled(label: string): HTMLElement[] {
    return Array.from(host().querySelectorAll<HTMLElement>('button, a, [role="button"]')).filter(
        (control) => control.textContent?.trim() === label
    );
}

function saveButton(): HTMLButtonElement {
    const [save] = controlsLabelled('Save');
    expect(save, 'the Save button').toBeDefined();
    return save as HTMLButtonElement;
}

function isDisabled(button: HTMLButtonElement): boolean {
    return button.disabled || button.getAttribute('aria-disabled') === 'true';
}

/** The AI model pickers: "AI model for all agents" first, then, once "Choose per agent" is open, one per slot. */
function modelPickers(): HTMLElement[] {
    return Array.from(host().querySelectorAll<HTMLElement>('app-llm-model-selector'));
}

function openPicker(picker: HTMLElement): void {
    picker.querySelector<HTMLButtonElement>('button.selected-model')!.click();
    fixture.detectChanges();
}

function chooseModel(modelName: string): void {
    const option = Array.from(overlay().querySelectorAll<HTMLElement>('[data-test="llm-model-selector-option"]')).find(
        (candidate) => candidate.querySelector('.model-name')?.textContent?.trim() === modelName
    );
    expect(option, `the model "${modelName}" in the open picker`).toBeDefined();
    option!.querySelector('button')!.click();
    fixture.detectChanges();
}

function pickModel(picker: HTMLElement, modelName: string): void {
    openPicker(picker);
    chooseModel(modelName);
}

function openChoosePerAgent(): void {
    const [link] = controlsLabelled('Choose per agent');
    expect(link, 'the "Choose per agent" link').toBeDefined();
    link.click();
    fixture.detectChanges();
    expect(modelPickers(), 'the shared picker and one per slot').toHaveLength(4);
}

/** Clicks Save and returns the save request it sent. */
async function save(): Promise<TestRequest> {
    saveButton().click();
    return nextRequest('POST', SAVE_URL);
}

afterEach(() => {
    vi.unstubAllGlobals();
});

describe('SaveExampleAsFlowDialogComponent save body', () => {
    it('sends "Use Default", no overrides and the only collection when the user saves without changes', async () => {
        await openDialog();

        const request = await save();

        expect(request.request.body).toEqual({
            name: 'Triage',
            label_ids: [],
            llm_config: 'use-default',
            llm_overrides: {},
            knowledge: DOCS_PICK,
        });
    });

    it('sends only the slot the user changed and kept, not one changed and reset', async () => {
        await openDialog();
        openChoosePerAgent();
        const [, researcher, writer] = modelPickers();

        pickModel(researcher, 'claude-backup');
        pickModel(writer, 'gemini-extra');
        const resets = controlsLabelled('Reset');
        expect(resets, 'a Reset link on each changed slot').toHaveLength(2);
        resets[1].click();
        fixture.detectChanges();
        const request = await save();

        expect(request.request.body.llm_overrides).toEqual({ [RESEARCHER_SLOT]: 2 });
    });

    it('makes the user pick a model when a role the example uses has no usable default', async () => {
        await openDialog({ body: saveOptions({ default_llm_config_ids: { agent: 1, cdt: null } }) });
        const [shared] = modelPickers();

        expect(shared.querySelector('button.selected-model')!.classList, 'an empty shared picker').toContain(
            'placeholder'
        );
        expect(isDisabled(saveButton())).toBe(true);
        openPicker(shared);
        const useDefault = overlay().querySelector<HTMLButtonElement>(
            '[data-test="llm-model-selector-default-option"]'
        );
        expect(useDefault, '"Use Default" in the shared picker').not.toBeNull();
        expect(useDefault!.disabled).toBe(true);

        chooseModel('gemini-extra');
        const request = await save();

        expect(request.request.body).toEqual({
            name: 'Triage',
            label_ids: [],
            llm_config: 3,
            llm_overrides: {},
            knowledge: DOCS_PICK,
        });
    });

    it('sends no shared model once every slot has its own, and refuses Save while one is left', async () => {
        await openDialog({ body: saveOptions({ default_llm_config_ids: { agent: 1, cdt: null } }) });
        openChoosePerAgent();
        const [, researcher, writer, router] = modelPickers();

        pickModel(researcher, 'claude-backup');
        pickModel(writer, 'gemini-extra');
        expect(isDisabled(saveButton()), 'Save with the router on the empty shared choice').toBe(true);
        pickModel(router, 'gpt-primary');
        expect(isDisabled(saveButton()), 'Save with every slot chosen').toBe(false);
        const request = await save();

        // toEqual: a key left undefined is dropped from the JSON sent, as a missing one is.
        expect(request.request.body).toEqual({
            name: 'Triage',
            label_ids: [],
            llm_overrides: { [RESEARCHER_SLOT]: 2, [WRITER_SLOT]: 3, [ROUTER_SLOT]: 1 },
            knowledge: DOCS_PICK,
        });
    });
});

describe('SaveExampleAsFlowDialogComponent refused Save', () => {
    it.each([
        {
            case: 'no usable AI model',
            options: { body: saveOptions({ llm_config_ids: [], default_llm_config_ids: { agent: null, cdt: null } }) },
            shown: null,
        },
        {
            case: 'no usable index for the knowledge slot',
            options: { body: saveOptions({ knowledge: { [DOCS_SLOT]: [] } }) },
            shown: null,
        },
        {
            case: 'the choices refused',
            options: {
                body: errorEnvelope(
                    'client_error',
                    'permission_denied',
                    'You do not have permission to read AI models.'
                ),
                status: 403,
                statusText: 'Forbidden',
            },
            shown: 'You do not have permission to read AI models.',
        },
    ])('keeps Save disabled with $case', async ({ options, shown }) => {
        await openDialog(options);

        if (shown !== null) expect(host().textContent).toContain(shown);
        const button = saveButton();
        expect(isDisabled(button)).toBe(true);
        button.click();
        await settle();
        http.expectNone({ method: 'POST', url: SAVE_URL });
    });
});

describe('SaveExampleAsFlowDialogComponent failed save', () => {
    it('reloads the choices after a 404, keeps those still offered and empties a removed one', async () => {
        await openDialog();
        pickModel(modelPickers()[0], 'claude-backup');
        openChoosePerAgent();
        pickModel(modelPickers()[1], 'gemini-extra');

        (await save()).flush(errorEnvelope('client_error', 'not_found', 'Not found.'), {
            status: 404,
            statusText: 'Not Found',
        });
        // Model 3 was deleted meanwhile.
        (await nextRequest('GET', SAVE_OPTIONS_URL)).flush(saveOptions({ llm_config_ids: [1, 2] }));
        await settle();
        const request = await save();

        expect(request.request.body).toEqual({
            name: 'Triage',
            label_ids: [],
            llm_config: 2,
            llm_overrides: {},
            knowledge: DOCS_PICK,
        });
    });

    it.each([
        {
            status: 403,
            statusText: 'Forbidden',
            body: errorEnvelope('client_error', 'permission_denied', 'You do not have permission to create agents.'),
            shown: 'You do not have permission to create agents.',
        },
        {
            status: 400,
            statusText: 'Bad Request',
            body: errorEnvelope(
                'validation_error',
                'max_length',
                'Ensure this field has no more than 255 characters.',
                'name'
            ),
            // The banner may name the field in its own words; the reason is what it must carry.
            shown: 'Ensure this field has no more than 255 characters.',
        },
    ])(
        "shows the server's message after a $status and reloads nothing",
        async ({ status, statusText, body, shown }) => {
            await openDialog();

            (await save()).flush(body, { status, statusText });
            await settle();

            const banners = Array.from(host().querySelectorAll('app-error-banner'), (banner) => banner.textContent);
            expect(banners.join(' ')).toContain(shown);
            http.expectNone({ method: 'GET', url: SAVE_OPTIONS_URL });
        }
    );
});

describe('SaveExampleAsFlowDialogComponent successful save', () => {
    it.each([
        { needsEnvironmentBuild: true, mentionsEnvironment: true },
        { needsEnvironmentBuild: false, mentionsEnvironment: false },
    ])(
        'confirms the saved name and opens the new flow (environment build needed: $needsEnvironmentBuild)',
        async ({ needsEnvironmentBuild, mentionsEnvironment }) => {
            await openDialog();
            let toasts: ToastMessage[] = [];
            TestBed.inject(ToastService).toasts$.subscribe((shown) => (toasts = shown));

            (await save()).flush(
                { flow_id: 42, name: 'Triage (2)', needs_environment_build: needsEnvironmentBuild },
                { status: 201, statusText: 'Created' }
            );

            await vi.waitFor(() => expect(TestBed.inject(Router).url).toBe('/flows/42'));
            const confirmations = toasts.filter((toast) => toast.type === 'success');
            expect(confirmations).toHaveLength(1);
            expect(confirmations[0].message).toContain('Triage (2)');
            expect(/virtual environment/i.test(confirmations[0].message)).toBe(mentionsEnvironment);
        }
    );
});
