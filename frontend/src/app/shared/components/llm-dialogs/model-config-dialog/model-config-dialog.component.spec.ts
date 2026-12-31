import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import {
    CatalogModel,
    CatalogProvider,
    EmbeddingConfig,
    GetLlmConfigRequest,
    ModelSchemas,
    Secret,
} from '@shared/models';
import { SecretsApiService } from '@shared/services';
import { of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef } from '../../dialog-shell/testing/fake-dialog-ref';
import { ModelConfigDialogComponent, ModelConfigDialogData } from './model-config-dialog.component';

const PROVIDER_KEY_HELP = 'The stored secret that holds the provider key: the API key from your AI provider';

/** A provider that is not the LLM option, unless `fields` say so. */
function catalogProvider(
    fields: Omit<CatalogProvider, 'links_llm_config'> & { links_llm_config?: boolean }
): CatalogProvider {
    return { links_llm_config: false, ...fields };
}

const OPENAI = catalogProvider({
    name: 'openai',
    label: 'OpenAI',
    recommended: true,
    custom_models: true,
    custom_models_allowed: true,
    main_secret_label: 'Provider key',
    main_secret_help_text: PROVIDER_KEY_HELP,
});
/** Its main secret is a PEM private key, not an API key. */
const OCI = catalogProvider({
    name: 'oci',
    label: 'Oracle Cloud',
    recommended: false,
    custom_models: true,
    custom_models_allowed: true,
    main_secret_label: 'Private key',
    main_secret_help_text: 'The stored secret that holds your OCI API signing key: the full PEM private key',
});

const LARGE_MODEL: CatalogModel = {
    name: 'gpt-large',
    recommended: true,
    deprecation_date: null,
    limits: { max_output_tokens: 16384 },
    custom: false,
    is_favorite: false,
};
const SMALL_MODEL: CatalogModel = {
    name: 'gpt-small',
    recommended: false,
    deprecation_date: null,
    limits: { max_output_tokens: 8192 },
    custom: false,
    is_favorite: false,
};
const OTHER = catalogProvider({
    name: 'other',
    label: 'Other',
    recommended: false,
    custom_models: false,
    custom_models_allowed: false,
    main_secret_label: 'Provider key',
    main_secret_help_text: PROVIDER_KEY_HELP,
});
const PROD_KEY = { id: 3, name: 'prod-key', tail: 'abcd' } as Secret;

const NO_CONNECTION: ModelSchemas['connection'] = { type: 'object', properties: {}, additionalProperties: false };

/** Takes `seed`, and up to 16384 output tokens. */
const LARGE_SCHEMAS: ModelSchemas = {
    parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
            temperature: {
                type: 'number',
                title: 'Temperature',
                default: 0.7,
                minimum: 0,
                maximum: 2,
                'x-step': 0.01,
                'x-widget': 'slider',
            },
            max_tokens: {
                type: 'integer',
                title: 'Max tokens',
                default: 4096,
                minimum: 1,
                maximum: 16384,
                'x-widget': 'stepper',
            },
            seed: { type: ['integer', 'null'], title: 'Seed', default: null, 'x-widget': 'stepper' },
        },
    },
    connection: NO_CONNECTION,
    defaults: { temperature: 0.7, max_tokens: 4096 },
};

/** No `seed`, at most 8192 output tokens, and a reasoning effort. */
const SMALL_SCHEMAS: ModelSchemas = {
    parameters: {
        type: 'object',
        additionalProperties: false,
        properties: {
            temperature: LARGE_SCHEMAS.parameters.properties['temperature'],
            max_tokens: { ...LARGE_SCHEMAS.parameters.properties['max_tokens'], maximum: 8192 },
            reasoning_effort: {
                type: 'string',
                title: 'Reasoning effort',
                default: 'medium',
                enum: ['low', 'medium', 'high'],
                'x-widget': 'select',
            },
        },
    },
    connection: NO_CONNECTION,
    defaults: { temperature: 0.7, max_tokens: 4096, reasoning_effort: 'medium' },
};

/** The large model with a setting its control shows in percent. */
const PERCENT_SCHEMAS: ModelSchemas = {
    ...LARGE_SCHEMAS,
    parameters: {
        ...LARGE_SCHEMAS.parameters,
        properties: {
            ...LARGE_SCHEMAS.parameters.properties,
            top_p: {
                type: 'number',
                title: 'Top P',
                default: 0.9,
                minimum: 0.01,
                maximum: 0.9,
                'x-scale': 100,
                'x-widget': 'percent',
            },
        },
    },
};

/** What the catalog answers for a model of a provider it does not know: no setting and no connection field. */
const UNKNOWN_MODEL_SCHEMAS: ModelSchemas = {
    parameters: { type: 'object', additionalProperties: false, properties: {} },
    connection: NO_CONNECTION,
    defaults: {},
};

/** The large model behind a proxy: a base URL and a secret, both optional. */
const PROXY_SCHEMAS: ModelSchemas = {
    ...LARGE_SCHEMAS,
    connection: {
        type: 'object',
        additionalProperties: false,
        properties: {
            base_url: { type: 'string', title: 'Base URL', 'x-widget': 'text' },
            aws_access_key_id: { type: 'string', title: 'AWS access key ID', 'x-widget': 'secret' },
        },
    },
};

const STORED_CONFIG: GetLlmConfigRequest = {
    id: 3,
    custom_name: 'support assistant',
    model: 11,
    provider: 'openai',
    model_name: 'gpt-large',
    api_key_secret_id: null,
    parameters: { temperature: 0.2, max_tokens: 10000, seed: 42 },
    connection: {},
    needs_review: false,
    review_reasons: [],
    model_allowed: true,
    timeout: 120,
    is_visible: true,
    extra_headers: {},
    input_cost_per_token: null,
    output_cost_per_token: null,
    tags: [],
    created_at: null,
    needs_prompt_cache_markers: false,
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

/** The fields the catalog replaced; no write may carry them any more. */
const FLAT_FIELDS = ['temperature', 'top_p', 'max_tokens', 'seed', 'reasoning_effort', 'base_url', 'api_version'];

// The dialog's buttons collapse on overflow and observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => {
    vi.unstubAllGlobals();
    vi.useRealTimers();
});

interface Rendered {
    fixture: ComponentFixture<ModelConfigDialogComponent>;
    http: HttpTestingController;
}

function render(data: ModelConfigDialogData, secrets: Secret[] = []): Rendered {
    TestBed.configureTestingModule({
        providers: [
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as ConfigService },
            { provide: DIALOG_DATA, useValue: data },
            {
                provide: DialogRef,
                useValue: createFakeDialogRef(),
            },
            {
                provide: SecretsApiService,
                useValue: {
                    getSecrets: () => of(secrets),
                    getBinnedSecrets: () => of([]),
                } as unknown as SecretsApiService,
            },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } as unknown as ToastService },
        ],
    });
    const fixture = TestBed.createComponent(ModelConfigDialogComponent);
    fixture.detectChanges();
    return { fixture, http: TestBed.inject(HttpTestingController) };
}

function answer(rendered: Rendered, url: string, body: object, params: Record<string, string> = {}): TestRequest {
    const request = rendered.http.expectOne(
        (candidate) =>
            candidate.url === url &&
            Object.entries(params).every(([name, value]) => candidate.params.get(name) === value)
    );
    request.flush(body);
    rendered.fixture.detectChanges();
    return request;
}

/** Opens the catalog with the large model's config, as the edit button does. */
function renderEdit(
    config: GetLlmConfigRequest = STORED_CONFIG,
    schemas: ModelSchemas = LARGE_SCHEMAS,
    providers: CatalogProvider[] = [OPENAI]
): Rendered {
    const rendered = render({ kind: 'llm', configId: config.id });
    answer(rendered, '/api/ai-models/providers/', providers);
    answer(rendered, '/api/llm-configs/3/', config);
    answer(rendered, '/api/ai-models/models/', [LARGE_MODEL, SMALL_MODEL], { provider: 'openai' });
    answer(rendered, '/api/ai-models/schemas/', schemas, { model: 'gpt-large' });
    return rendered;
}

/** A new LLM config named, with OpenAI chosen and its models listed. */
function renderCreate(secrets: Secret[] = []): Rendered {
    const rendered = render({ kind: 'llm' }, secrets);
    answer(rendered, '/api/ai-models/providers/', [OPENAI, OTHER]);
    typeName(rendered.fixture, 'support assistant');
    choose(rendered.fixture, '.dialog__provider', 'OpenAI');
    answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai', search: '' });
    return rendered;
}

function typeName(fixture: ComponentFixture<ModelConfigDialogComponent>, text: string): void {
    const name = element(fixture).querySelector<HTMLInputElement>('app-custom-input input')!;
    name.value = text;
    name.dispatchEvent(new Event('input'));
}

/** The model's schemas come from the network once; a model chosen again is answered from the catalog's cache. */
function answerSchemasIfAsked(rendered: Rendered, model: string, schemas: ModelSchemas): void {
    rendered.http
        .match((candidate) => candidate.url === '/api/ai-models/schemas/' && candidate.params.get('model') === model)
        .forEach((request) => request.flush(schemas));
    rendered.fixture.detectChanges();
}

function refuse(rendered: Rendered, url: string, errors: { field: string | null; reason: string }[]): void {
    saveButton(rendered.fixture).click();
    rendered.http.expectOne(url).flush(
        {
            type: 'client_error',
            errors: errors.map(({ field, reason }) => ({
                code: 'invalid',
                detail: reason,
                attr: field,
                context: null,
            })),
        },
        { status: 400, statusText: 'Bad Request' }
    );
    rendered.fixture.detectChanges();
}

function banner(fixture: ComponentFixture<ModelConfigDialogComponent>): string {
    return element(fixture).querySelector('app-error-banner')!.textContent!.trim();
}

function element(fixture: ComponentFixture<ModelConfigDialogComponent>): HTMLElement {
    return fixture.nativeElement as HTMLElement;
}

/** Picks `option` in the select inside `selector`, as a click on it and then on the option does. */
function choose(fixture: ComponentFixture<ModelConfigDialogComponent>, selector: string, option: string): void {
    element(fixture).querySelector<HTMLButtonElement>(`${selector} .selector__btn`)!.click();
    fixture.detectChanges();
    Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
        .find((button) => button.querySelector('.selector__text')?.textContent?.trim() === option)!
        .click();
    fixture.detectChanges();
}

/** The issues panel's cards, as the "Show issues" toggle opens it to list them. */
function issues(
    fixture: ComponentFixture<ModelConfigDialogComponent>
): { label: string; title: string; message: string }[] {
    openIssuesPanel(fixture);
    return Array.from(element(fixture).querySelectorAll('.issues-panel__item'), (item) => ({
        label: item.querySelector('.issues-panel__label')?.textContent?.trim() ?? '',
        title: item.querySelector('.issues-panel__title')?.textContent?.trim() ?? '',
        message: item.querySelector('.issues-panel__message')?.textContent?.trim() ?? '',
    }));
}

/** Warning-change messages, matching the old `.dialog__change-list` tests. */
function changeList(fixture: ComponentFixture<ModelConfigDialogComponent>): string[] {
    return issues(fixture)
        .filter((item) => item.title === 'Will change when you save' || item.title === 'Changed for the new model')
        .map((item) => `${item.label}: ${item.message}`);
}

/** Clicks the "N issues" pill in the header, if it is shown, so the issues panel is rendered. */
function openIssuesPanel(fixture: ComponentFixture<ModelConfigDialogComponent>): void {
    if (element(fixture).querySelector('.issues-panel')) return;
    const toggle = element(fixture).querySelector<HTMLButtonElement>('app-button[aria-expanded] button');
    toggle?.click();
    fixture.detectChanges();
}

function issuesPanel(fixture: ComponentFixture<ModelConfigDialogComponent>): HTMLElement | null {
    return element(fixture).querySelector('.issues-panel');
}

/** The message of the issues panel's "Configuration needs review" card. */
function reviewMessage(fixture: ComponentFixture<ModelConfigDialogComponent>): string | undefined {
    return issues(fixture).find((item) => item.title === 'Configuration needs review')?.message;
}

function buttonLabelled(fixture: ComponentFixture<ModelConfigDialogComponent>, label: string): HTMLButtonElement {
    return Array.from(element(fixture).querySelectorAll<HTMLButtonElement>('app-button button')).find(
        (button) => button.textContent?.trim() === label
    )!;
}

/** The dialog's primary action: "Create configuration" or "Save changes". */
function saveButton(fixture: ComponentFixture<ModelConfigDialogComponent>): HTMLButtonElement {
    return element(fixture).querySelector<HTMLButtonElement>('[data-test="model-config-save-button"] button')!;
}

function save(rendered: Rendered, url: string, method: 'POST' | 'PUT' | 'PATCH'): Record<string, unknown> {
    saveButton(rendered.fixture).click();
    const request = rendered.http.expectOne((candidate) => candidate.url === url && candidate.method === method);
    return request.request.body as Record<string, unknown>;
}

/** The price field a user finds by its label. */
function priceInput(fixture: ComponentFixture<ModelConfigDialogComponent>, label: RegExp): HTMLInputElement {
    const field = Array.from(element(fixture).querySelectorAll('app-input-number')).find((candidate) =>
        label.test(candidate.querySelector('app-tooltip')?.textContent ?? '')
    );
    if (!field) throw new Error(`No price field labelled ${label}`);
    return field.querySelector('input')!;
}

function typePrice(fixture: ComponentFixture<ModelConfigDialogComponent>, label: RegExp, text: string): void {
    const input = priceInput(fixture, label);
    input.value = text;
    input.dispatchEvent(new Event('input'));
    input.dispatchEvent(new Event('blur'));
    fixture.detectChanges();
}

describe('ModelConfigDialogComponent', () => {
    it('fits the settings to a newly chosen model, lists every change, and saves the model by provider and name', () => {
        const rendered = renderEdit();

        choose(rendered.fixture, '.dialog__model', 'gpt-small');
        answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

        expect(changeList(rendered.fixture)).toEqual([
            'Max tokens: 10000 → 8192',
            'Seed: removed (was 42), the new model does not support it',
            'Reasoning effort: added, set to Medium',
        ]);
        const body = save(rendered, '/api/llm-configs/3/', 'PUT');
        expect(body).toEqual(expect.objectContaining({ id: 3, provider: 'openai', model_name: 'gpt-small' }));
        expect(body).not.toHaveProperty('model');
        expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 8192, reasoning_effort: 'medium' });
    });

    it('puts every setting back to its default with "Set defaults"', () => {
        const rendered = renderEdit();

        buttonLabelled(rendered.fixture, 'Set defaults').click();
        rendered.fixture.detectChanges();

        const body = save(rendered, '/api/llm-configs/3/', 'PUT');
        expect(body['parameters']).toEqual({ temperature: 0.7, max_tokens: 4096 });
    });

    it('creates a config from the provider, the model name, its settings and its connection, with no flat fields', () => {
        const rendered = render({ kind: 'llm' });
        answer(rendered, '/api/ai-models/providers/', [OPENAI]);
        const name = element(rendered.fixture).querySelector<HTMLInputElement>('app-custom-input input')!;
        name.value = 'support assistant';
        name.dispatchEvent(new Event('input'));

        choose(rendered.fixture, '.dialog__provider', 'OpenAI');
        answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai', search: '' });
        choose(rendered.fixture, '.dialog__model', 'gpt-large');
        answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-large' });

        const body = save(rendered, '/api/llm-configs/', 'POST');
        expect(body).toEqual(
            expect.objectContaining({
                provider: 'openai',
                model_name: 'gpt-large',
                parameters: { temperature: 0.7, max_tokens: 4096 },
                connection: {},
            })
        );
        expect(body).not.toHaveProperty('model');
        for (const field of FLAT_FIELDS) expect(body).not.toHaveProperty(field);
        expect(issuesPanel(rendered.fixture)).toBeNull();
        expect(changeList(rendered.fixture)).toEqual([]);
    });

    describe('a stored config opened for editing', () => {
        it('is fitted to its own model, lists what that changed, and saves without the unsupported setting', () => {
            const rendered = renderEdit(
                {
                    ...STORED_CONFIG,
                    parameters: {
                        temperature: 0.2,
                        max_tokens: 20000,
                        top_p: 1,
                        frequency_penalty: 0.5,
                        presence_penalty: null,
                    },
                },
                PERCENT_SCHEMAS
            );

            // Marked by no review, so the panel waits for a click.
            expect(issuesPanel(rendered.fixture)).toBeNull();
            expect(changeList(rendered.fixture)).toEqual([
                'Max tokens: 20000 → 16384',
                'Top P: 100% → 90%',
                'frequency_penalty: 0.5 is not supported by this model and will be removed when you save',
                // Stored as "not set": there is no old value to name.
                'presence_penalty: not supported by this model and will be removed when you save',
            ]);
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 16384, top_p: 0.9 });
        });

        it('opens with the issues panel open when it needs review, until the user closes it', () => {
            const rendered = renderEdit({
                ...STORED_CONFIG,
                needs_review: true,
                review_reasons: ['Deprecated model.'],
            });

            expect(issuesPanel(rendered.fixture)).not.toBeNull();
            // Nothing changes on save, so the server's reasons stand alone.
            expect(reviewMessage(rendered.fixture)).toBe('Deprecated model.');

            element(rendered.fixture).querySelector<HTMLButtonElement>('button[aria-label="Close issues"]')!.click();
            rendered.fixture.detectChanges();
            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            expect(issuesPanel(rendered.fixture)).toBeNull();
        });

        it('says how to keep the settings a save would remove, until another model is chosen', () => {
            const reason = 'top_k: Not supported for this provider and model.';
            const rendered = renderEdit({
                ...STORED_CONFIG,
                parameters: { temperature: 0.2, top_k: 40 },
                needs_review: true,
                review_reasons: [reason],
            });

            expect(reviewMessage(rendered.fixture)).toBe(
                `${reason} Choose another model to keep the settings listed below, or save to apply the changes.`
            );

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            // The reasons are about the stored model, so they go with it and come back with it.
            expect(reviewMessage(rendered.fixture)).toBeUndefined();
            expect(changeList(rendered.fixture)).toContain(
                'top_k: removed (was 40), the new model does not support it'
            );

            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            answerSchemasIfAsked(rendered, 'gpt-large', LARGE_SCHEMAS);

            expect(reviewMessage(rendered.fixture)).toBe(reason);
        });

        it('asks to check the changes when a save would only adjust settings', () => {
            const rendered = renderEdit({
                ...STORED_CONFIG,
                parameters: { ...STORED_CONFIG.parameters, temperature: 5 },
                needs_review: true,
                review_reasons: ['temperature: 5 is greater than the maximum of 2'],
            });

            expect(changeList(rendered.fixture)).toEqual(['Temperature: 5 → 2']);
            expect(reviewMessage(rendered.fixture)).toBe(
                'temperature: 5 is greater than the maximum of 2. Check the changes listed below, then save to apply them.'
            );
        });

        it('closes the issues panel when the newly chosen model leaves nothing to list', () => {
            const rendered = renderEdit({
                ...STORED_CONFIG,
                needs_review: true,
                review_reasons: ['Deprecated model.'],
            });

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-small' });

            expect(issuesPanel(rendered.fixture)).toBeNull();
        });

        it('lists nothing about the stored model once another provider is chosen', () => {
            const rendered = renderEdit(
                {
                    ...STORED_CONFIG,
                    parameters: { temperature: 0.2, top_k: 40 },
                    needs_review: true,
                    review_reasons: ['Deprecated model.'],
                },
                LARGE_SCHEMAS,
                [OPENAI, OTHER]
            );
            expect(changeList(rendered.fixture)).not.toEqual([]);

            choose(rendered.fixture, '.dialog__provider', 'Other');

            expect(changeList(rendered.fixture)).toEqual([]);
            expect(reviewMessage(rendered.fixture)).toBeUndefined();
        });

        it('resends a stored connection field the model does not list, unchanged and without showing it', () => {
            const rendered = renderEdit(
                { ...STORED_CONFIG, connection: { base_url: 'https://proxy.example.com', region: 'eu' } },
                PROXY_SCHEMAS
            );

            expect(element(rendered.fixture).querySelector('[data-field="region"]')).toBeNull();
            expect(changeList(rendered.fixture)).toEqual([]);
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['connection']).toEqual({ base_url: 'https://proxy.example.com', region: 'eu' });
        });

        it('drops that connection field with a model switch, and lists it', () => {
            const rendered = renderEdit({ ...STORED_CONFIG, connection: { region: 'eu' } }, PROXY_SCHEMAS);

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            expect(changeList(rendered.fixture)).toContain(
                'region: connection field removed, the new model does not use it'
            );
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['connection']).toEqual({});
        });

        it('opens a config without a model with nothing to look up, and saves it once a model is picked', () => {
            const rendered = render({ kind: 'llm', configId: STORED_CONFIG.id });
            answer(rendered, '/api/ai-models/providers/', [OPENAI]);
            answer(rendered, '/api/llm-configs/3/', { ...STORED_CONFIG, provider: null, model_name: null });

            rendered.http.expectNone((candidate) => candidate.url.startsWith('/api/ai-models/models/'));
            rendered.http.expectNone((candidate) => candidate.url.startsWith('/api/ai-models/schemas/'));

            choose(rendered.fixture, '.dialog__provider', 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai' });
            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-large' });

            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body).toEqual(expect.objectContaining({ id: 3, provider: 'openai', model_name: 'gpt-large' }));
            expect(body).not.toHaveProperty('model');
        });

        it('closes instead of leaving an empty form to save when the config cannot be loaded', () => {
            const rendered = render({ kind: 'llm', configId: STORED_CONFIG.id });
            answer(rendered, '/api/ai-models/providers/', [OPENAI]);

            rendered.http
                .expectOne('/api/llm-configs/3/')
                .flush('unavailable', { status: 500, statusText: 'Server Error' });
            rendered.fixture.detectChanges();

            expect(TestBed.inject(DialogRef).close).toHaveBeenCalled();
            expect(element(rendered.fixture).querySelector('.dialog__body')).toBeNull();
        });
    });

    describe('a model switch', () => {
        it('lists only the last switch after switching away and back, and saves the own model by its id with the value it lost', () => {
            const rendered = renderEdit();

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });
            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            answerSchemasIfAsked(rendered, 'gpt-large', LARGE_SCHEMAS);

            const changes = changeList(rendered.fixture);
            expect(changes).toContain('Reasoning effort: removed (was Medium), the new model does not support it');
            expect(changes).not.toContain('Max tokens: 10000 → 8192');
            expect(changes).not.toContain('Seed: removed (was 42), the new model does not support it');
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 8192, seed: 42 });
            expect(body['model']).toBe(11);
        });

        it('gives the values an unknown model dropped on opening to a model that takes them', () => {
            const rendered = renderEdit(
                {
                    ...STORED_CONFIG,
                    parameters: { temperature: 0.2, max_tokens: 20000, seed: 42, made_up_setting: 1 },
                },
                UNKNOWN_MODEL_SCHEMAS
            );
            expect(changeList(rendered.fixture)).toEqual([
                'temperature: 0.2 is not supported by this model and will be removed when you save',
                'max_tokens: 20000 is not supported by this model and will be removed when you save',
                'seed: 42 is not supported by this model and will be removed when you save',
                'made_up_setting: 1 is not supported by this model and will be removed when you save',
            ]);

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            const changes = changeList(rendered.fixture);
            // No schema seen so far describes them, so they go by their raw names.
            expect(changes).toContain('seed: removed (was 42), the new model does not support it');
            expect(changes).toContain('made_up_setting: removed (was 1), the new model does not support it');
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 8192, reasoning_effort: 'medium' });
        });

        it("gives a value an earlier switch dropped to another provider's model that takes it", () => {
            const rendered = render({ kind: 'llm', configId: STORED_CONFIG.id });
            answer(rendered, '/api/ai-models/providers/', [OPENAI, OTHER]);
            answer(rendered, '/api/llm-configs/3/', STORED_CONFIG);
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL, SMALL_MODEL], { provider: 'openai' });
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-large' });
            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            choose(rendered.fixture, '.dialog__provider', 'Other');
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'other-large' }], {
                provider: 'other',
            });
            choose(rendered.fixture, '.dialog__model', 'other-large');
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'other-large' });

            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 8192, seed: 42 });
        });

        it('lists a removed percent setting with its old value in percent', () => {
            const rendered = renderEdit({ ...STORED_CONFIG, parameters: { top_p: 0.8 } }, PERCENT_SCHEMAS);

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            expect(changeList(rendered.fixture)).toContain(
                'Top P: removed (was 80%), the new model does not support it'
            );
        });

        it("drops a model's settings still on their way when the provider changes", () => {
            const rendered = renderCreate();
            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            const pending = rendered.http.expectOne((candidate) => candidate.url === '/api/ai-models/schemas/');

            choose(rendered.fixture, '.dialog__provider', 'Other');
            if (!pending.cancelled) pending.flush(LARGE_SCHEMAS);
            rendered.fixture.detectChanges();

            expect(element(rendered.fixture).querySelector('app-schema-form')).toBeNull();
            expect(element(rendered.fixture).querySelector('.dialog__model .selector__btn')!.textContent).not.toContain(
                'gpt-large'
            );
        });

        it('saves a model name typed into the search of a provider that takes custom models', () => {
            const rendered = renderCreate();
            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();
            const search = document.querySelector<HTMLInputElement>('.selector__search')!;
            search.value = 'my-finetune';
            search.dispatchEvent(new Event('input'));
            rendered.fixture.detectChanges();

            Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
                .find((option) => option.textContent?.trim() === 'Use "my-finetune"')!
                .click();
            rendered.fixture.detectChanges();
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'my-finetune' });

            const body = save(rendered, '/api/llm-configs/', 'POST');
            expect(body).toEqual(expect.objectContaining({ provider: 'openai', model_name: 'my-finetune' }));
        });
    });

    it('sends a picked secret connection field as its marker', () => {
        const rendered = renderCreate([PROD_KEY]);
        choose(rendered.fixture, '.dialog__model', 'gpt-large');
        answer(rendered, '/api/ai-models/schemas/', PROXY_SCHEMAS, { model: 'gpt-large' });

        choose(rendered.fixture, '[data-field="aws_access_key_id"]', 'prod-key');

        const body = save(rendered, '/api/llm-configs/', 'POST');
        expect(body['connection']).toEqual({ aws_access_key_id: 'epicstaff_secret(prod-key)' });
    });

    describe('the main secret field', () => {
        const OCI_TEXT = { label: 'Private key', help: OCI.main_secret_help_text };

        /** The field's label and the text of its help tooltip. */
        function mainSecret(fixture: ComponentFixture<ModelConfigDialogComponent>): { label: string; help: string } {
            const field = fixture.debugElement.query(By.css('[formcontrolname="api_key_secret_id"]'));
            return {
                label: field.query(By.css('.tooltip-label-text')).nativeElement.textContent.trim(),
                help: field.query(By.directive(MatTooltip)).injector.get(MatTooltip).message,
            };
        }

        /** The stored OCI config, its model list and its model's settings, up to the shown Connection section. */
        function answerOciConfig(rendered: Rendered): void {
            answer(rendered, '/api/llm-configs/3/', { ...STORED_CONFIG, provider: 'oci' });
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'oci' });
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-large' });
        }

        it.each([
            { provider: OCI, text: OCI_TEXT },
            { provider: OPENAI, text: { label: 'Provider key', help: PROVIDER_KEY_HELP } },
        ])('is named as the catalog names it for a new $provider.label config', ({ provider, text }) => {
            const rendered = render({ kind: 'llm' });
            answer(rendered, '/api/ai-models/providers/', [OPENAI, OCI]);
            choose(rendered.fixture, '.dialog__provider', provider.label);
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: provider.name, search: '' });
            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'gpt-large' });

            expect(mainSecret(rendered.fixture)).toEqual(text);
        });

        it('is named for OCI in a stored OCI config, the providers having arrived first', () => {
            const rendered = render({ kind: 'llm', configId: STORED_CONFIG.id });
            answer(rendered, '/api/ai-models/providers/', [OPENAI, OCI]);
            answerOciConfig(rendered);

            expect(mainSecret(rendered.fixture)).toEqual(OCI_TEXT);
        });

        it('is renamed for OCI in a stored OCI config once the providers arrive after the config', () => {
            const rendered = render({ kind: 'llm', configId: STORED_CONFIG.id });
            answerOciConfig(rendered);
            expect(mainSecret(rendered.fixture)).toEqual({ label: 'Provider key', help: PROVIDER_KEY_HELP });

            answer(rendered, '/api/ai-models/providers/', [OPENAI, OCI]);

            expect(mainSecret(rendered.fixture)).toEqual(OCI_TEXT);
        });
    });

    describe('a refused save', () => {
        it('says an error for a field that is not on screen, and one for another field, in the banner', () => {
            const rendered = renderEdit();

            refuse(rendered, '/api/llm-configs/3/', [
                { field: 'parameters.max_tokens', reason: 'Must be at most 16384.' },
                { field: 'parameters.top_k', reason: 'Not a setting of this model.' },
                { field: 'custom_name', reason: 'Already taken.' },
            ]);

            expect(element(rendered.fixture).querySelector('[data-field="max_tokens"]')!.textContent).toContain(
                'Must be at most 16384.'
            );
            expect(banner(rendered.fixture)).toContain('Not a setting of this model.');
            expect(banner(rendered.fixture)).toContain('Already taken.');
            expect(banner(rendered.fixture)).not.toContain('Must be at most 16384.');
        });
    });

    describe("a config whose model the organization's allowed models leave out", () => {
        const BLOCKED: GetLlmConfigRequest = {
            ...STORED_CONFIG,
            model_allowed: false,
            needs_review: true,
            review_reasons: ['Model is not allowed in this organization.', 'The model left the catalog.'],
        };

        function modelButton(rendered: Rendered): HTMLButtonElement {
            return element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!;
        }

        function providerButton(rendered: Rendered): HTMLButtonElement {
            return element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__provider .selector__btn')!;
        }

        it('opens with no model and no Save, still says why, and saves the model picked next by name', () => {
            const rendered = render({ kind: 'llm', configId: BLOCKED.id });
            answer(rendered, '/api/ai-models/providers/', [OPENAI]);
            answer(rendered, '/api/llm-configs/3/', BLOCKED);
            answer(rendered, '/api/ai-models/models/', [SMALL_MODEL], { provider: 'openai' });

            rendered.http.expectNone((candidate) => candidate.url.startsWith('/api/ai-models/schemas/'));
            expect(providerButton(rendered).textContent).toContain('OpenAI');
            expect(modelButton(rendered).textContent).toContain('Select a model');
            expect(saveButton(rendered.fixture).disabled).toBe(true);
            const reviewIssues = issues(rendered.fixture).filter((item) => item.title === 'Configuration needs review');
            expect(reviewIssues[0].message).toContain('Model is not allowed in this organization.');

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });

            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body).toEqual(
                expect.objectContaining({
                    provider: 'openai',
                    model_name: 'gpt-small',
                    custom_name: 'support assistant',
                })
            );
            expect(body).not.toHaveProperty('model');
        });

        it.each([
            { order: 'providers first', providersFirst: true },
            { order: 'config first', providersFirst: false },
        ])('clears its provider too when the organization no longer offers it ($order)', ({ providersFirst }) => {
            const rendered = render({ kind: 'llm', configId: BLOCKED.id });
            if (providersFirst) answer(rendered, '/api/ai-models/providers/', [OTHER]);
            answer(rendered, '/api/llm-configs/3/', BLOCKED);
            if (!providersFirst) answer(rendered, '/api/ai-models/providers/', [OTHER]);
            rendered.http
                .match((candidate) => candidate.url === '/api/ai-models/models/')
                .forEach((request) => request.flush([SMALL_MODEL]));
            rendered.fixture.detectChanges();

            expect(providerButton(rendered).textContent).toContain('Select a provider');
            expect(modelButton(rendered).disabled).toBe(true);
            expect(saveButton(rendered.fixture).disabled).toBe(true);
            rendered.http.expectNone((candidate) => candidate.url.startsWith('/api/ai-models/schemas/'));
        });
    });

    describe('the hint under the model list of a provider that takes custom models', () => {
        const NO_MODELS_HINT = 'No allowed models for this provider. Type a custom model name.';
        const NOT_LISTED_HINT = "Not listed? Type the model's name in the search and pick it.";
        const TYPED_OTHER: CatalogProvider = { ...OTHER, custom_models_allowed: true };

        function modelHint(rendered: Rendered): string | undefined {
            return element(rendered.fixture)
                .querySelector('.dialog__model')!
                .parentElement!.querySelector('app-hint-message')
                ?.textContent?.trim();
        }

        function chooseProvider(rendered: Rendered, label: string): void {
            choose(rendered.fixture, '.dialog__provider', label);
        }

        function renderProviders(): Rendered {
            const rendered = render({ kind: 'llm' });
            answer(rendered, '/api/ai-models/providers/', [OPENAI, TYPED_OTHER]);
            return rendered;
        }

        it('says no model is allowed when the provider lists none, and still takes a typed name', () => {
            const rendered = renderProviders();
            typeName(rendered.fixture, 'support assistant');
            chooseProvider(rendered, 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [], { provider: 'openai', search: '' });

            expect(modelHint(rendered)).toBe(NO_MODELS_HINT);

            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();
            const search = document.querySelector<HTMLInputElement>('.selector__search')!;
            search.value = 'my-finetune';
            search.dispatchEvent(new Event('input'));
            rendered.fixture.detectChanges();
            Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
                .find((option) => option.textContent?.trim() === 'Use "my-finetune"')!
                .click();
            rendered.fixture.detectChanges();
            answer(rendered, '/api/ai-models/schemas/', LARGE_SCHEMAS, { model: 'my-finetune' });

            const body = save(rendered, '/api/llm-configs/', 'POST');
            expect(body).toEqual(expect.objectContaining({ provider: 'openai', model_name: 'my-finetune' }));
        });

        it('keeps the "Not listed?" hint when the provider lists a model', () => {
            const rendered = renderProviders();
            chooseProvider(rendered, 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai', search: '' });

            expect(modelHint(rendered)).toBe(NOT_LISTED_HINT);
        });

        it('keeps the "Not listed?" hint when a search finds nothing', () => {
            vi.useFakeTimers();
            const rendered = renderProviders();
            chooseProvider(rendered, 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai', search: '' });
            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();
            const search = document.querySelector<HTMLInputElement>('.selector__search')!;
            search.value = 'nothing-like-it';
            search.dispatchEvent(new Event('input'));
            vi.advanceTimersByTime(300);
            answer(rendered, '/api/ai-models/models/', [], { provider: 'openai', search: 'nothing-like-it' });

            expect(modelHint(rendered)).toBe(NOT_LISTED_HINT);
        });

        it("does not say it while the next provider's models load", () => {
            const rendered = renderProviders();
            chooseProvider(rendered, 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [], { provider: 'openai', search: '' });

            chooseProvider(rendered, 'Other');

            expect(modelHint(rendered)).toBe(NOT_LISTED_HINT);
            answer(rendered, '/api/ai-models/models/', [], { provider: 'other', search: '' });
            expect(modelHint(rendered)).toBe(NO_MODELS_HINT);
        });
    });

    it('offers no typed model name where the organization does not allow custom models', () => {
        const rendered = render({ kind: 'llm' });
        answer(rendered, '/api/ai-models/providers/', [{ ...OPENAI, custom_models_allowed: false }]);
        choose(rendered.fixture, '.dialog__provider', 'OpenAI');
        answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { provider: 'openai', search: '' });

        expect(element(rendered.fixture).textContent).not.toContain('Not listed?');
        element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
        rendered.fixture.detectChanges();
        const search = document.querySelector<HTMLInputElement>('.selector__search')!;
        search.value = 'my-finetune';
        search.dispatchEvent(new Event('input'));
        rendered.fixture.detectChanges();

        expect(
            Array.from(document.querySelectorAll('.selector__option')).some((option) =>
                option.textContent?.includes('Use "my-finetune"')
            )
        ).toBe(false);
    });

    it('says there is nothing to pick, instead of empty lists, when no provider is available', () => {
        const rendered = render({ kind: 'llm' });
        answer(rendered, '/api/ai-models/providers/', []);

        const text = element(rendered.fixture).textContent!.replace(/\s+/g, ' ');
        expect(text).toContain('No models available');
        expect(text).toContain('Ask an organization admin to enable models.');
        expect(element(rendered.fixture).querySelector('.dialog__provider')).toBeNull();
        expect(saveButton(rendered.fixture).disabled).toBe(true);
    });

    describe('favorite models', () => {
        /** A new LLM config with OpenAI chosen, its `models` listed and the model list open. */
        function openModelList(models: CatalogModel[]): Rendered {
            const rendered = render({ kind: 'llm' });
            answer(rendered, '/api/ai-models/providers/', [OPENAI, OTHER]);
            choose(rendered.fixture, '.dialog__provider', 'OpenAI');
            answer(rendered, '/api/ai-models/models/', models, { provider: 'openai', search: '' });
            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();
            return rendered;
        }

        /** The open list, top to bottom: group headings as `# name`, then the options. */
        function listed(): string[] {
            return Array.from(
                document.querySelectorAll('.selector__group-label, .selector__option .selector__text'),
                (node) =>
                    node.classList.contains('selector__group-label')
                        ? `# ${node.textContent!.trim()}`
                        : node.textContent!.trim()
            );
        }

        /** The star of the first row of `model`, which is its Favorites row when it has one. */
        function star(model: string): HTMLButtonElement {
            return document.querySelector<HTMLButtonElement>(
                `.selector__option-action[aria-label="Favorite ${model}"]`
            )!;
        }

        function favoriteRequest(rendered: Rendered, method: 'POST' | 'DELETE'): TestRequest {
            return rendered.http.expectOne(
                (candidate) => candidate.url === '/api/ai-models/favorite/' && candidate.method === method
            );
        }

        it('puts the star back when the server refuses it', () => {
            const rendered = openModelList([LARGE_MODEL, SMALL_MODEL]);

            star('gpt-large').click();
            rendered.fixture.detectChanges();
            favoriteRequest(rendered, 'POST').flush(
                {
                    type: 'client_error',
                    errors: [{ code: 'not_found', detail: 'Unknown model.', attr: null, context: null }],
                },
                { status: 404, statusText: 'Not Found' }
            );
            rendered.fixture.detectChanges();

            expect(listed()).toEqual(['gpt-large', 'gpt-small']);
            expect(star('gpt-large').getAttribute('aria-pressed')).toBe('false');
        });

        it('ignores another click on a star whose toggle still waits for the server', () => {
            const rendered = openModelList([LARGE_MODEL, SMALL_MODEL]);

            star('gpt-large').click();
            rendered.fixture.detectChanges();
            star('gpt-large').click();
            rendered.fixture.detectChanges();

            favoriteRequest(rendered, 'POST').flush(null);
            rendered.http.verify();
            expect(star('gpt-large').getAttribute('aria-pressed')).toBe('true');
        });

        it('keeps a star toggled here over a list loaded before the toggle reached the server', () => {
            const rendered = openModelList([LARGE_MODEL, SMALL_MODEL]);
            star('gpt-large').click();
            rendered.fixture.detectChanges();
            favoriteRequest(rendered, 'POST').flush(null);

            // Close the list, leave the provider and come back: the list arrives without the new star.
            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();
            choose(rendered.fixture, '.dialog__provider', 'Other');
            answer(rendered, '/api/ai-models/models/', [], { provider: 'other' });
            choose(rendered.fixture, '.dialog__provider', 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [LARGE_MODEL, SMALL_MODEL], { provider: 'openai' });
            element(rendered.fixture).querySelector<HTMLButtonElement>('.dialog__model .selector__btn')!.click();
            rendered.fixture.detectChanges();

            expect(listed()).toEqual(['# Favorites', 'gpt-large', '# All models', 'gpt-large', 'gpt-small']);
        });
    });

    describe('an embedding config', () => {
        const EMBEDDING_SCHEMAS: ModelSchemas = {
            parameters: {
                type: 'object',
                additionalProperties: false,
                properties: {
                    dimensions: {
                        type: 'integer',
                        title: 'Dimensions',
                        default: 1536,
                        minimum: 1,
                        maximum: 3072,
                        'x-widget': 'stepper',
                    },
                },
            },
            connection: NO_CONNECTION,
            defaults: { dimensions: 1536 },
        };
        const STORED_EMBEDDING: EmbeddingConfig = {
            id: 5,
            custom_name: 'search index',
            model: 21,
            provider: 'openai',
            model_name: 'embed-large',
            api_key_secret_id: 3,
            is_visible: true,
            extra_headers: {},
            parameters: { dimensions: 256 },
            connection: {},
            needs_review: false,
            review_reasons: [],
            model_allowed: true,
            created_at: null,
            created_by: null,
            last_edited_by: null,
            last_edited_at: null,
        };

        it('is created with its API key and the settings of its model, and no LLM-only fields', () => {
            const rendered = render({ kind: 'embedding' }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', [OPENAI], { kind: 'embedding' });
            typeName(rendered.fixture, 'search index');
            choose(rendered.fixture, '.dialog__provider', 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'embed-large' }]);
            choose(rendered.fixture, '.dialog__model', 'embed-large');
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { kind: 'embedding' });
            choose(rendered.fixture, '[formcontrolname="api_key_secret_id"]', 'prod-key');

            const body = save(rendered, '/api/embedding-configs/', 'POST');

            expect(body).toEqual(
                expect.objectContaining({
                    custom_name: 'search index',
                    provider: 'openai',
                    model_name: 'embed-large',
                    api_key_secret_id: 3,
                    parameters: { dimensions: 1536 },
                })
            );
            for (const field of ['timeout', 'input_cost_per_token', 'output_cost_per_token']) {
                expect(body).not.toHaveProperty(field);
            }
        });

        it('is created without an API key, for a provider that needs none', () => {
            const rendered = render({ kind: 'embedding' }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', [OPENAI], { kind: 'embedding' });
            typeName(rendered.fixture, 'search index');
            choose(rendered.fixture, '.dialog__provider', 'OpenAI');
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'embed-large' }]);
            choose(rendered.fixture, '.dialog__model', 'embed-large');
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { kind: 'embedding' });

            const body = save(rendered, '/api/embedding-configs/', 'POST');

            expect(body).toEqual(expect.objectContaining({ custom_name: 'search index', api_key_secret_id: null }));
        });

        it('is edited with its stored settings and saved by its model id', () => {
            const rendered = render({ kind: 'embedding', configId: 5 }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', [OPENAI], { kind: 'embedding' });
            answer(rendered, '/api/embedding-configs/5/', STORED_EMBEDDING);
            answer(rendered, '/api/ai-models/models/', [], { provider: 'openai' });
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { model: 'embed-large' });

            const body = save(rendered, '/api/embedding-configs/5/', 'PUT');

            expect(body).toEqual(
                expect.objectContaining({
                    id: 5,
                    model: 21,
                    custom_name: 'search index',
                    api_key_secret_id: 3,
                    parameters: { dimensions: 256 },
                })
            );
        });

        it('drops the review of its stored model once another model is chosen', () => {
            const rendered = render({ kind: 'embedding', configId: 5 }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', [OPENAI], { kind: 'embedding' });
            answer(rendered, '/api/embedding-configs/5/', {
                ...STORED_EMBEDDING,
                needs_review: true,
                review_reasons: ['Deprecated model.'],
            });
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'embed-small' }]);
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { model: 'embed-large' });
            expect(reviewMessage(rendered.fixture)).toBe('Deprecated model.');

            choose(rendered.fixture, '.dialog__model', 'embed-small');
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { model: 'embed-small' });

            expect(reviewMessage(rendered.fixture)).toBeUndefined();
        });

        it('stays open with its edits and says why when the server refuses it while its collections index', () => {
            const reason =
                'These collections are indexing with this embedding model now: docs, wiki. ' +
                'Stop indexing, or wait for it to finish, before you change the model or its dimensions.';
            const rendered = render({ kind: 'embedding', configId: 5 }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', [OPENAI], { kind: 'embedding' });
            answer(rendered, '/api/embedding-configs/5/', STORED_EMBEDDING);
            answer(rendered, '/api/ai-models/models/', [], { provider: 'openai' });
            answer(rendered, '/api/ai-models/schemas/', EMBEDDING_SCHEMAS, { model: 'embed-large' });
            // Only a change of the vectors (here, one more dimension) is refused while indexing.
            element(rendered.fixture)
                .querySelector<HTMLButtonElement>('[data-field="dimensions"] button[aria-label="Increase"]')!
                .click();
            rendered.fixture.detectChanges();

            saveButton(rendered.fixture).click();
            const refused = rendered.http.expectOne('/api/embedding-configs/5/');
            expect(refused.request.body).toEqual(expect.objectContaining({ parameters: { dimensions: 257 } }));
            refused.flush(
                {
                    type: 'client_error',
                    errors: [
                        {
                            code: 'embedding_indexing_in_progress',
                            detail: reason,
                            attr: null,
                            context: { collections: ['docs', 'wiki'] },
                        },
                    ],
                },
                { status: 409, statusText: 'Conflict' }
            );
            rendered.fixture.detectChanges();

            expect(banner(rendered.fixture)).toContain(reason);
            expect(element(rendered.fixture).querySelector('[data-field="dimensions"]')!.textContent).not.toContain(
                reason
            );
            expect(TestBed.inject(ToastService).error).not.toHaveBeenCalled();
            expect(TestBed.inject(ToastService).success).not.toHaveBeenCalled();
            expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

            // Once indexing is stopped, the same edits can be saved again without retyping them.
            const retried = save(rendered, '/api/embedding-configs/5/', 'PUT');
            expect(retried).toEqual(
                expect.objectContaining({
                    id: 5,
                    model: 21,
                    custom_name: 'search index',
                    parameters: { dimensions: 257 },
                })
            );
        });
    });

    describe('a decision model config', () => {
        // Widened first: the catalog's name of the kind is new to `ModelKind`.
        const DECISION = 'decision' as string as ModelConfigDialogData['kind'];
        const URL = '/api/decision-configs/';
        const NO_CUSTOM_MODELS = {
            recommended: false,
            custom_models: false,
            custom_models_allowed: false,
            main_secret_label: 'Provider key',
            main_secret_help_text: PROVIDER_KEY_HELP,
        };
        const TYPESAFE = catalogProvider({ ...NO_CUSTOM_MODELS, name: 'typesafe', label: 'TypeSafe' });
        const CLOUDFLARE = catalogProvider({
            ...NO_CUSTOM_MODELS,
            name: 'cloudflare',
            label: 'Cloudflare Workers AI',
        });
        const STRANDS = catalogProvider({ ...NO_CUSTOM_MODELS, name: 'strands_decider', label: 'Strands Decider' });
        const LLM_OPTION = catalogProvider({
            ...NO_CUSTOM_MODELS,
            name: 'llm',
            label: 'LLM',
            links_llm_config: true,
        });
        const PROVIDERS = [TYPESAFE, CLOUDFLARE, STRANDS, LLM_OPTION];
        const BASE_URL = 'https://decider.example.com';
        const OPTIONAL_BASE_URL: ModelSchemas = {
            parameters: { type: 'object', properties: {}, additionalProperties: false },
            connection: {
                type: 'object',
                additionalProperties: false,
                properties: { base_url: { type: 'string', title: 'Base URL', 'x-widget': 'text' } },
            },
            defaults: {},
        };
        const REQUIRED_BASE_URL: ModelSchemas = {
            ...OPTIONAL_BASE_URL,
            connection: { ...OPTIONAL_BASE_URL.connection, required: ['base_url'] },
        };
        const BLOCKED_REASON = 'Model is not allowed in this organization.';
        const LLM_BLOCKED_REASON = 'LLM configurations are not allowed for decision models in this organization.';

        const STORED = {
            id: 11,
            custom_name: 'Jev prod',
            provider: 'typesafe',
            model_name: 'typesafe/jev-1.14.0',
            api_key_secret_id: 3 as number | null,
            llm_config: null as number | null,
            connection: {},
            needs_review: false,
            review_reasons: [] as string[],
            model_allowed: true,
        };
        const STORED_LLM = {
            ...STORED,
            custom_name: 'Judge',
            provider: 'llm',
            model_name: null,
            api_key_secret_id: null,
            llm_config: 7,
        };

        function listOf(results: object[]): object {
            return { count: results.length, next: null, previous: null, results };
        }

        /** A new config named, with the providers loaded. */
        function renderNew(): Rendered {
            const rendered = render({ kind: DECISION }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', PROVIDERS, { kind: 'decision' });
            typeName(rendered.fixture, 'Judge');
            return rendered;
        }

        /** The stored config opened; the dialog may read it by its id or from the list. */
        function renderStored(
            config: Omit<typeof STORED, 'model_name'> & { model_name: string | null },
            providers = PROVIDERS
        ): Rendered {
            const rendered = render({ kind: DECISION, configId: config.id }, [PROD_KEY]);
            answer(rendered, '/api/ai-models/providers/', providers, { kind: 'decision' });
            const request = rendered.http.expectOne(
                (candidate) => candidate.method === 'GET' && candidate.url.startsWith(URL)
            );
            request.flush(request.request.url === `${URL}${config.id}/` ? config : listOf([config]));
            rendered.fixture.detectChanges();
            return rendered;
        }

        function chooseModel(
            rendered: Rendered,
            provider: CatalogProvider,
            model: string,
            schemas = OPTIONAL_BASE_URL
        ): void {
            choose(rendered.fixture, '.dialog__provider', provider.label);
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: model }], {
                kind: 'decision',
                provider: provider.name,
            });
            choose(rendered.fixture, '.dialog__model', model);
            answer(rendered, '/api/ai-models/schemas/', schemas, { kind: 'decision', model });
        }

        function chooseKey(rendered: Rendered): void {
            choose(rendered.fixture, '[formcontrolname="api_key_secret_id"]', 'prod-key');
        }

        function typeBaseUrl(rendered: Rendered): void {
            const input = element(rendered.fixture).querySelector<HTMLInputElement>('[data-field="base_url"] input')!;
            input.value = BASE_URL;
            input.dispatchEvent(new Event('input'));
            rendered.fixture.detectChanges();
        }

        function answerLlmConfigs(rendered: Rendered): void {
            answer(
                rendered,
                '/api/llm-configs/',
                listOf([
                    { ...STORED_CONFIG, id: 7, custom_name: 'gpt-judge' },
                    { ...STORED_CONFIG, id: 8, custom_name: 'claude-judge' },
                ])
            );
        }

        function chooseLlmConfig(rendered: Rendered, name: string): void {
            const field = Array.from(element(rendered.fixture).querySelectorAll('app-select')).find(
                (select) => select.querySelector('.tooltip-label-text')?.textContent?.trim() === 'LLM configuration'
            );
            if (!field) throw new Error('No "LLM configuration" field');
            field.querySelector<HTMLButtonElement>('.selector__btn')!.click();
            rendered.fixture.detectChanges();
            Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'))
                .find((option) => option.textContent?.includes(name))!
                .click();
            rendered.fixture.detectChanges();
        }

        function selected(rendered: Rendered, field: 'provider' | 'model'): string {
            return element(rendered.fixture).querySelector(`.dialog__${field} .selector__btn`)!.textContent!.trim();
        }

        function reviewText(rendered: Rendered): string {
            return issues(rendered.fixture)
                .map((issue) => issue.message)
                .join(' ');
        }

        /** The error the Model select is described by; null while it has none. */
        function modelError(rendered: Rendered): string | null {
            const id = element(rendered.fixture)
                .querySelector('.dialog__model .selector__btn')!
                .getAttribute('aria-describedby');
            return id && element(rendered.fixture).querySelector(`[id="${id}"]`)!.textContent!.trim();
        }

        function expectSaveBlocked(rendered: Rendered): void {
            saveButton(rendered.fixture).click();
            rendered.http.expectNone((candidate) => candidate.method !== 'GET');
        }

        it.each([
            { key: 'with', api_key_secret_id: 3 },
            { key: 'without', api_key_secret_id: null },
        ])('is created $key a key for a provider whose base URL is optional', ({ api_key_secret_id }) => {
            const rendered = renderNew();
            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            if (api_key_secret_id) chooseKey(rendered);

            expect(save(rendered, URL, 'POST')).toEqual({
                custom_name: 'Judge',
                provider: 'typesafe',
                model_name: 'typesafe/jev-1.14.0',
                api_key_secret_id,
                llm_config: null,
                connection: {},
            });
        });

        it('is created without a key for a provider that needs only a base URL', () => {
            const rendered = renderNew();
            chooseModel(rendered, STRANDS, 'strands_decider/hobson', REQUIRED_BASE_URL);
            typeBaseUrl(rendered);

            expect(save(rendered, URL, 'POST')).toEqual({
                custom_name: 'Judge',
                provider: 'strands_decider',
                model_name: 'strands_decider/hobson',
                api_key_secret_id: null,
                llm_config: null,
                connection: { base_url: BASE_URL },
            });
        });

        it('is created for the LLM option once an LLM configuration is picked', () => {
            const rendered = renderNew();
            choose(rendered.fixture, '.dialog__provider', 'LLM');
            answerLlmConfigs(rendered);
            expectSaveBlocked(rendered);

            chooseLlmConfig(rendered, 'claude-judge');

            expect(save(rendered, URL, 'POST')).toEqual({
                custom_name: 'Judge',
                provider: 'llm',
                model_name: null,
                api_key_secret_id: null,
                llm_config: 8,
                connection: {},
            });
        });

        it('is linked to another LLM configuration', () => {
            const rendered = renderStored(STORED_LLM);
            answerLlmConfigs(rendered);

            chooseLlmConfig(rendered, 'claude-judge');

            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...STORED_LLM, ...body }).toEqual({ ...STORED_LLM, llm_config: 8 });
        });

        it('keeps the link to an LLM configuration in the recycle bin on a rename', () => {
            const rendered = renderStored(STORED_LLM);
            answer(rendered, '/api/llm-configs/', listOf([]));
            answer(rendered, '/api/llm-configs/recycle-bin/', listOf([{ id: 7, name: 'gpt-judge' }]));

            typeName(rendered.fixture, 'Judge 2');

            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...STORED_LLM, ...body }).toEqual({ ...STORED_LLM, custom_name: 'Judge 2' });
        });

        it('is not saved while the required base URL is empty', () => {
            const rendered = renderNew();
            chooseModel(rendered, CLOUDFLARE, 'cloudflare/clef', REQUIRED_BASE_URL);
            chooseKey(rendered);

            expectSaveBlocked(rendered);

            typeBaseUrl(rendered);
            expect(save(rendered, URL, 'POST')).toEqual(
                expect.objectContaining({ api_key_secret_id: 3, connection: { base_url: BASE_URL } })
            );
        });

        it('drops the model, the key and the base URL when switched to the LLM option', () => {
            const rendered = renderNew();
            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);
            typeBaseUrl(rendered);

            choose(rendered.fixture, '.dialog__provider', 'LLM');
            answerLlmConfigs(rendered);
            chooseLlmConfig(rendered, 'gpt-judge');

            expect(save(rendered, URL, 'POST')).toEqual({
                custom_name: 'Judge',
                provider: 'llm',
                model_name: null,
                api_key_secret_id: null,
                llm_config: 7,
                connection: {},
            });
        });

        it('keeps the picked key when switched to another catalog provider', () => {
            const rendered = renderNew();
            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);

            chooseModel(rendered, CLOUDFLARE, 'cloudflare/clef', REQUIRED_BASE_URL);
            typeBaseUrl(rendered);

            expect(save(rendered, URL, 'POST')).toEqual({
                custom_name: 'Judge',
                provider: 'cloudflare',
                model_name: 'cloudflare/clef',
                api_key_secret_id: 3,
                llm_config: null,
                connection: { base_url: BASE_URL },
            });
        });

        it('unlinks the LLM configuration when switched from the LLM option to a catalog provider', () => {
            const rendered = renderStored(STORED_LLM);
            answerLlmConfigs(rendered);

            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);

            expect(save(rendered, `${URL}11/`, 'PATCH')).toEqual(
                expect.objectContaining({ provider: 'typesafe', api_key_secret_id: 3, llm_config: null })
            );
        });

        it('shows the key and the reasons the server has now, not the ones it was last opened with', () => {
            const { fixture, http } = renderStored(STORED);
            fixture.destroy();
            const current = {
                ...STORED,
                api_key_secret_id: null,
                needs_review: true,
                review_reasons: ['No provider key is selected.'],
            };

            const reopened = { fixture: TestBed.createComponent(ModelConfigDialogComponent), http };
            reopened.fixture.detectChanges();
            answer(reopened, '/api/ai-models/providers/', PROVIDERS);
            http.match((candidate) => candidate.url.startsWith(URL)).forEach((request) =>
                request.flush(listOf([current]))
            );
            reopened.fixture.detectChanges();
            answerSchemasIfAsked(reopened, 'typesafe/jev-1.14.0', OPTIONAL_BASE_URL);

            expect(reviewText(reopened)).toContain('No provider key is selected.');
            expect(
                element(reopened.fixture).querySelector('[formcontrolname="api_key_secret_id"] .selector__btn')!
                    .textContent
            ).not.toContain('prod-key');
        });

        it('keeps its review after a switch, as the reason may be about its key', () => {
            const rendered = renderStored({
                ...STORED,
                api_key_secret_id: null,
                needs_review: true,
                review_reasons: ['No provider key is selected.'],
            });

            chooseModel(rendered, CLOUDFLARE, 'cloudflare/clef', REQUIRED_BASE_URL);

            expect(reviewMessage(rendered.fixture)).toBe('No provider key is selected.');
        });

        it('opens without the provider an import could not keep, and saves once everything missing is picked', () => {
            const imported = {
                ...STORED,
                provider: '',
                model_name: null,
                api_key_secret_id: null,
                needs_review: true,
                review_reasons: ['No provider is selected.'],
            };
            const rendered = renderStored(imported);

            expect(issuesPanel(rendered.fixture)).not.toBeNull();
            expect(reviewText(rendered)).toContain('No provider is selected.');
            expectSaveBlocked(rendered);

            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);

            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...imported, ...body }).toEqual({
                ...imported,
                provider: 'typesafe',
                model_name: 'typesafe/jev-1.14.0',
                api_key_secret_id: 3,
            });
        });

        it('opens without a model the organization blocks, says why, and saves the model picked next', () => {
            const blocked = { ...STORED, needs_review: true, review_reasons: [BLOCKED_REASON], model_allowed: false };
            const rendered = renderStored(blocked);
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'typesafe/jev-1.13.0' }], {
                kind: 'decision',
                provider: 'typesafe',
            });

            expect(selected(rendered, 'provider')).toBe('TypeSafe');
            expect(selected(rendered, 'model')).not.toContain('jev-1.14.0');
            expect(reviewText(rendered)).toContain(BLOCKED_REASON);
            expectSaveBlocked(rendered);

            choose(rendered.fixture, '.dialog__model', 'typesafe/jev-1.13.0');
            answer(rendered, '/api/ai-models/schemas/', OPTIONAL_BASE_URL, { model: 'typesafe/jev-1.13.0' });

            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...blocked, ...body }).toEqual({ ...blocked, model_name: 'typesafe/jev-1.13.0' });
        });

        it('opens without the LLM option the organization blocks, says why, and unlinks the LLM configuration', () => {
            const blocked = {
                ...STORED_LLM,
                needs_review: true,
                review_reasons: [LLM_BLOCKED_REASON],
                model_allowed: false,
            };
            const rendered = renderStored(blocked, [TYPESAFE]);

            expect(selected(rendered, 'provider').toLowerCase()).not.toContain('llm');
            expect(reviewText(rendered)).toContain(LLM_BLOCKED_REASON);
            expectSaveBlocked(rendered);

            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);

            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...blocked, ...body }).toEqual({
                ...blocked,
                provider: 'typesafe',
                model_name: 'typesafe/jev-1.14.0',
                api_key_secret_id: 3,
                llm_config: null,
            });
        });

        describe('stored with a required value missing', () => {
            const WITHOUT_BASE_URL = {
                provider: 'cloudflare',
                model_name: 'cloudflare/clef',
                api_key_secret_id: null,
                llm_config: null,
                connection: {},
            };
            const WITHOUT_MODEL = {
                provider: 'typesafe',
                model_name: null,
                api_key_secret_id: 3,
                llm_config: null,
                connection: {},
            };
            const WITHOUT_LINK = {
                provider: 'llm',
                model_name: null,
                api_key_secret_id: null,
                llm_config: null,
                connection: {},
            };

            function answerModels(rendered: Rendered): void {
                answer(rendered, '/api/ai-models/models/', [LARGE_MODEL], { kind: 'decision' });
            }

            function answerModelsAndSchemas(rendered: Rendered): void {
                answerModels(rendered);
                answer(rendered, '/api/ai-models/schemas/', REQUIRED_BASE_URL, { model: 'cloudflare/clef' });
            }

            it.each([
                { missing: 'base URL', fields: WITHOUT_BASE_URL, answerOpening: answerModelsAndSchemas },
                { missing: 'model', fields: WITHOUT_MODEL, answerOpening: answerModels },
                { missing: 'LLM configuration', fields: WITHOUT_LINK, answerOpening: answerLlmConfigs },
            ])('is renamed without its $missing, which is sent back as stored', ({ fields, answerOpening }) => {
                const rendered = renderStored({ ...STORED, ...fields });
                answerOpening(rendered);

                typeName(rendered.fixture, 'Renamed');

                expect(save(rendered, `${URL}11/`, 'PATCH')).toEqual({ custom_name: 'Renamed', ...fields });
            });

            it.each([
                {
                    refused: 'once another value changes',
                    model_allowed: true,
                    answerOpening: answerModelsAndSchemas,
                    change: chooseKey,
                },
                {
                    refused: 'under a new name while the organization blocks its model',
                    model_allowed: false,
                    answerOpening: answerModels,
                    change: (rendered: Rendered) => typeName(rendered.fixture, 'Renamed'),
                },
            ])('is not saved $refused', ({ model_allowed, answerOpening, change }) => {
                const rendered = renderStored({ ...STORED, ...WITHOUT_BASE_URL, model_allowed });
                answerOpening(rendered);

                change(rendered);

                expectSaveBlocked(rendered);
            });
        });

        it('keeps showing a model that left the catalog, and keeps it on a rename', () => {
            const outdated = {
                ...STORED,
                model_name: 'typesafe/jev-0.1.0',
                needs_review: true,
                review_reasons: ['Model left the catalog.'],
            };
            const rendered = renderStored(outdated);
            answer(rendered, '/api/ai-models/models/', [{ ...LARGE_MODEL, name: 'typesafe/jev-1.14.0' }]);
            answer(rendered, '/api/ai-models/schemas/', OPTIONAL_BASE_URL, { model: 'typesafe/jev-0.1.0' });

            expect(selected(rendered, 'model')).toContain('typesafe/jev-0.1.0');

            typeName(rendered.fixture, 'Jev archive');
            const body = save(rendered, `${URL}11/`, 'PATCH');
            expect({ ...outdated, ...body }).toEqual({ ...outdated, custom_name: 'Jev archive' });
        });

        it('stays open and says a refusal under the field it names, until that field is edited', () => {
            const rendered = renderStored(STORED);
            answer(rendered, '/api/ai-models/models/', [
                { ...LARGE_MODEL, name: 'typesafe/jev-1.14.0' },
                { ...LARGE_MODEL, name: 'typesafe/jev-1.13.0' },
            ]);
            answer(rendered, '/api/ai-models/schemas/', OPTIONAL_BASE_URL, { model: 'typesafe/jev-1.14.0' });
            expect(modelError(rendered)).toBeNull();

            refuse(rendered, `${URL}11/`, [{ field: 'model_name', reason: BLOCKED_REASON }]);

            expect(modelError(rendered)).toBe(BLOCKED_REASON);
            expect(banner(rendered.fixture)).toBe('');
            expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();

            choose(rendered.fixture, '.dialog__model', 'typesafe/jev-1.13.0');

            expect(modelError(rendered)).toBeNull();
            expect(element(rendered.fixture).textContent).not.toContain(BLOCKED_REASON);
        });

        it.each([
            { refusal: 'alone', fieldErrors: [], shownUnderModel: null },
            {
                refusal: 'next to one that names a field',
                fieldErrors: [{ field: 'model_name', reason: BLOCKED_REASON }],
                shownUnderModel: BLOCKED_REASON,
            },
        ])('says a refusal that names no field in the banner, $refusal', ({ fieldErrors, shownUnderModel }) => {
            const rendered = renderNew();
            chooseModel(rendered, TYPESAFE, 'typesafe/jev-1.14.0');
            chooseKey(rendered);

            refuse(rendered, URL, [{ field: null, reason: LLM_BLOCKED_REASON }, ...fieldErrors]);

            expect(banner(rendered.fixture)).toContain(LLM_BLOCKED_REASON);
            expect(banner(rendered.fixture)).not.toContain(BLOCKED_REASON);
            expect(modelError(rendered)).toBe(shownUnderModel);
        });
    });

    describe('cache prices', () => {
        it('are sent per token once the input and output prices are set', () => {
            const rendered = renderEdit();

            typePrice(rendered.fixture, /^Input price/, '2.5');
            typePrice(rendered.fixture, /^Output price/, '10');
            expect(priceInput(rendered.fixture, /cache read/i).disabled).toBe(false);
            expect(priceInput(rendered.fixture, /cache write/i).disabled).toBe(false);
            typePrice(rendered.fixture, /cache read/i, '0.1');
            typePrice(rendered.fixture, /cache write/i, '1.25');

            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['cache_read_cost_per_token']).toBeCloseTo(1e-7, 15);
            expect(body['cache_write_cost_per_token']).toBeCloseTo(1.25e-6, 15);
        });

        it('are emptied and saved as null once the input price is cleared', () => {
            const rendered = renderEdit({
                ...STORED_CONFIG,
                input_cost_per_token: 2.5e-6,
                output_cost_per_token: 1e-5,
                cache_read_cost_per_token: 1e-7,
                cache_write_cost_per_token: 1.25e-6,
            });

            typePrice(rendered.fixture, /^Input price/, '');

            for (const label of [/cache read/i, /cache write/i]) {
                expect(priceInput(rendered.fixture, label).disabled).toBe(true);
                expect(priceInput(rendered.fixture, label).value).toBe('');
            }
            // The server refuses an output price without an input price, so both go.
            typePrice(rendered.fixture, /^Output price/, '');
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['cache_read_cost_per_token']).toBeNull();
            expect(body['cache_write_cost_per_token']).toBeNull();
        });
    });
});
