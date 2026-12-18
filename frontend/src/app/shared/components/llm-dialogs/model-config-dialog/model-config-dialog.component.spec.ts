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
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ModelConfigDialogComponent, ModelConfigDialogData } from './model-config-dialog.component';

const PROVIDER_KEY_HELP = 'The stored secret that holds the provider key: the API key from your AI provider';
const OPENAI: CatalogProvider = {
    name: 'openai',
    label: 'OpenAI',
    recommended: true,
    custom_models: true,
    custom_models_allowed: true,
    main_secret_label: 'Provider key',
    main_secret_help_text: PROVIDER_KEY_HELP,
};
/** Its main secret is a PEM private key, not an API key. */
const OCI: CatalogProvider = {
    name: 'oci',
    label: 'Oracle Cloud',
    recommended: false,
    custom_models: true,
    custom_models_allowed: true,
    main_secret_label: 'Private key',
    main_secret_help_text: 'The stored secret that holds your OCI API signing key: the full PEM private key',
};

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
const OTHER: CatalogProvider = {
    name: 'other',
    label: 'Other',
    recommended: false,
    custom_models: false,
    custom_models_allowed: false,
    main_secret_label: 'Provider key',
    main_secret_help_text: PROVIDER_KEY_HELP,
};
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
            // Secrets are offered only with Use on them; these secrets carry no own actions, so the role decides.
            { provide: PermissionsService, useValue: { can: () => true, canAny: () => true } },
            { provide: ConfigService, useValue: { apiUrl: '/api/' } as ConfigService },
            { provide: DIALOG_DATA, useValue: data },
            {
                provide: DialogRef,
                useValue: { keydownEvents: new Subject<KeyboardEvent>(), close: vi.fn() } as unknown as DialogRef,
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
function renderEdit(config: GetLlmConfigRequest = STORED_CONFIG, schemas: ModelSchemas = LARGE_SCHEMAS): Rendered {
    const rendered = render({ kind: 'llm', configId: config.id });
    answer(rendered, '/api/ai-models/providers/', [OPENAI]);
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

function refuse(rendered: Rendered, url: string, errors: { field: string; reason: string }[]): void {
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
        .filter((item) => item.title === 'Fitted to the model' || item.title === 'Changed for the new model')
        .map((item) => `${item.label}: ${item.message}`);
}

/** Clicks the "N issues" pill in the header, if it is shown, so the issues panel is rendered. */
function openIssuesPanel(fixture: ComponentFixture<ModelConfigDialogComponent>): void {
    if (element(fixture).querySelector('.issues-panel')) return;
    const toggle = element(fixture).querySelector<HTMLButtonElement>('app-button[aria-expanded] button');
    toggle?.click();
    fixture.detectChanges();
}

function buttonLabelled(fixture: ComponentFixture<ModelConfigDialogComponent>, label: string): HTMLButtonElement {
    return Array.from(element(fixture).querySelectorAll<HTMLButtonElement>('app-button button')).find(
        (button) => button.textContent?.trim() === label
    )!;
}

/** The dialog's primary action: "Create configuration" or "Save changes". */
function saveButton(fixture: ComponentFixture<ModelConfigDialogComponent>): HTMLButtonElement {
    return Array.from(element(fixture).querySelectorAll<HTMLButtonElement>('.dialog__footer app-button button')).at(
        -1
    )!;
}

function save(rendered: Rendered, url: string, method: 'POST' | 'PUT'): Record<string, unknown> {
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
            'Seed: removed, the new model does not support it',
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
        expect(changeList(rendered.fixture)).toEqual([]);
    });

    describe('a stored config opened for editing', () => {
        it('is fitted to its own model, lists what that changed, and saves without the unsupported setting', () => {
            const schemas: ModelSchemas = {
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
            const rendered = renderEdit(
                {
                    ...STORED_CONFIG,
                    parameters: { temperature: 0.2, max_tokens: 20000, top_p: 1, frequency_penalty: 0.5 },
                },
                schemas
            );

            expect(changeList(rendered.fixture)).toEqual([
                'Max tokens: 20000 → 16384',
                'Top P: 100% → 90%',
                'frequency_penalty: removed, the model does not support it',
            ]);
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 16384, top_p: 0.9 });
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
        it('lists only the last switch after switching away and back, and saves the own model by its id', () => {
            const rendered = renderEdit();

            choose(rendered.fixture, '.dialog__model', 'gpt-small');
            answer(rendered, '/api/ai-models/schemas/', SMALL_SCHEMAS, { model: 'gpt-small' });
            choose(rendered.fixture, '.dialog__model', 'gpt-large');
            answerSchemasIfAsked(rendered, 'gpt-large', LARGE_SCHEMAS);

            expect(changeList(rendered.fixture)).toEqual([
                'Reasoning effort: removed, the new model does not support it',
            ]);
            const body = save(rendered, '/api/llm-configs/3/', 'PUT');
            expect(body['parameters']).toEqual({ temperature: 0.2, max_tokens: 8192 });
            expect(body['model']).toBe(11);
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
