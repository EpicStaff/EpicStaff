import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, DebugElement, Provider, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { AuthorshipDetailsDialogService, ModelConfigDialogComponent } from '@shared/components';
import {
    ActionCode,
    DecisionConfig,
    ElevenLabsRealtimeConfig,
    EmbeddingConfig,
    GeminiRealtimeConfig,
    GetDefaultModelsResponse,
    GetLlmConfigRequest,
    LlmLibraryModel,
    LlmLibraryProviderGroup,
    ModelTypes,
    OpenAIRealtimeConfig,
    ResourceCode,
    UserSummary,
} from '@shared/models';
import {
    BulkDeleteService,
    DecisionConfigService,
    DecisionConfigStorageService,
    DefaultModelsStorageService,
    EmbeddingConfigsService,
    EmbeddingConfigStorageService,
    LLMConfigService,
    LlmConfigStorageService,
    LLMLibraryService,
} from '@shared/services';
import { EMPTY, Observable, of } from 'rxjs';
import { Mock } from 'vitest';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { RecycleBinSettingsService } from '../../../../services/recycle-bin/recycle-bin-settings.service';
import { DefaultLlmsSectionComponent } from '../../components/default-llms-section/default-llms-section.component';
import { LlmLibraryCardComponent } from '../../components/llm-library-card/llm-library-card.component';
import { RealtimeConfigDialogComponent } from '../../components/realtime-config-dialog/realtime-config-dialog.component';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { AiModelsPageComponent } from './ai-models-page.component';

// An LLM config and an embedding config may share an id; the card's config type decides which one is meant.
const SHARED_ID = 3;

const OWNER: UserSummary = { id: 1, display_name: 'Ivan Bohun', avatar_url: null };

const LLM_CONFIG: GetLlmConfigRequest = {
    id: SHARED_ID,
    custom_name: 'gpt-4.1-chat',
    model: 10,
    provider: 'openai',
    model_name: 'gpt-4.1',
    api_key_secret_id: null,
    parameters: { temperature: 0.7 },
    connection: {},
    needs_review: false,
    review_reasons: [],
    model_allowed: true,
    timeout: null,
    is_visible: true,
    input_cost_per_token: null,
    output_cost_per_token: null,
    tags: [],
    created_at: '2026-03-12T13:28:23Z',
    needs_prompt_cache_markers: false,
    created_by: OWNER,
    last_edited_by: null,
    last_edited_at: null,
};

const EMBEDDING_CONFIG: EmbeddingConfig = {
    id: SHARED_ID,
    custom_name: 'text-embedding-3',
    model: 20,
    provider: 'openai',
    model_name: 'text-embedding-3-small',
    parameters: { task_type: 'retrieval_document' },
    connection: {},
    needs_review: false,
    review_reasons: [],
    model_allowed: true,
    api_key_secret_id: null,
    is_visible: true,
    extra_headers: {},
    created_at: '2026-04-01T08:00:00Z',
    created_by: OWNER,
    last_edited_by: OWNER,
    last_edited_at: '2026-04-02T08:00:00Z',
};

/** A TypeSafe config that needs no review, with `fields` on top. */
function decisionConfig(fields: object): DecisionConfig {
    const config = {
        id: 21,
        custom_name: 'Jev prod',
        provider: 'typesafe',
        model_name: 'typesafe/jev-1.14.0',
        api_key_secret_id: 5,
        llm_config: null,
        connection: {},
        needs_review: false,
        review_reasons: [],
        model_allowed: true,
        created_at: '2026-10-01T10:00:00Z',
        created_by: OWNER,
        last_edited_by: null,
        last_edited_at: null,
        ...fields,
    };
    return config as DecisionConfig;
}

const TYPESAFE_CONFIG = decisionConfig({});

const LLM_BACKED_CONFIG = decisionConfig({
    id: 22,
    custom_name: 'Judge',
    provider: 'llm',
    model_name: null,
    api_key_secret_id: null,
    llm_config: SHARED_ID,
});

/** What an import leaves of a config whose provider the catalog does not know. */
const IMPORTED_CONFIG = decisionConfig({
    id: 23,
    custom_name: 'Imported judge',
    provider: '',
    model_name: null,
    api_key_secret_id: null,
    needs_review: true,
    review_reasons: ['No provider is selected.'],
});

/** What tells the delete dialog that the configs go to the recycle bin and stay linked where they are used. */
const MOVES_TO_RECYCLE_BIN = { retentionDays: 30, keepsLinks: true };

const NO_REVIEW = { needs_review: false, review_reasons: [] };

const OPENAI_VOICE_CONFIG: OpenAIRealtimeConfig = {
    ...NO_REVIEW,
    id: 11,
    custom_name: 'OpenAI voice',
    api_key_secret_id: null,
    model_name: 'gpt-realtime-1.5',
    base_url: null,
    transcription_model_name: 'whisper-1',
    transcription_api_key_secret_id: null,
    voice_recognition_prompt: null,
    created_at: '2026-05-01T10:00:00Z',
    created_by: OWNER,
    last_edited_by: null,
    last_edited_at: null,
};

const ELEVENLABS_VOICE_CONFIG: ElevenLabsRealtimeConfig = {
    ...NO_REVIEW,
    id: 12,
    custom_name: 'ElevenLabs voice',
    api_key_secret_id: null,
    model_name: 'eleven_turbo_v2_5',
    language: null,
    created_at: '2026-05-02T10:00:00Z',
    created_by: OWNER,
    last_edited_by: null,
    last_edited_at: null,
};

const GEMINI_VOICE_CONFIG: GeminiRealtimeConfig = {
    ...NO_REVIEW,
    id: 13,
    custom_name: 'Gemini voice',
    api_key_secret_id: null,
    model_name: 'gemini-3.1-flash-live-preview',
    voice_recognition_prompt: null,
    created_at: null,
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

type VoiceConfig = OpenAIRealtimeConfig | ElevenLabsRealtimeConfig | GeminiRealtimeConfig;

const VOICE_CONFIGS: VoiceConfig[] = [OPENAI_VOICE_CONFIG, ELEVENLABS_VOICE_CONFIG, GEMINI_VOICE_CONFIG];

function libraryModel(configType: ModelTypes, id: number): LlmLibraryModel {
    return {
        id,
        customName: `${configType}-${id}`,
        modelName: `${configType}-model`,
        tags: [],
        temperature: 0.7,
        usedByCount: null,
        configType,
        needsReview: false,
        reviewReasons: [],
    };
}

function providerGroup(
    configType: ModelTypes,
    models: LlmLibraryModel[],
    providerName = 'OpenAI'
): LlmLibraryProviderGroup {
    return {
        id: `${providerName}-${configType}`,
        providerName,
        providerIconPath: providerName.toLowerCase(),
        models,
        configType,
    };
}

const NO_DEFAULTS: GetDefaultModelsResponse = {
    id: 1,
    agent_llm_config: null,
    flow_assistant_llm_config: null,
    cdt_llm_config: null,
    embedding_config: null,
};

/** The Default Models body loads and saves on its own; the page only places it. */
@Component({ selector: 'app-default-llms-section', template: '' })
class DefaultLlmsSectionStubComponent {}

// The header buttons collapse on overflow and observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
afterEach(() => vi.unstubAllGlobals());

function realtimeStorageStub(configs: VoiceConfig[] = []): object {
    return { configs: signal(configs), getAllConfigs: vi.fn(() => of(configs)) };
}

function render(
    models: LlmLibraryModel[],
    {
        grantedActions = [],
        queryParams = {},
        voiceConfigs = [],
        decisionConfigs = [TYPESAFE_CONFIG],
        defaults = NO_DEFAULTS,
        isRealtimeEnabled = true,
        providers = [],
    }: {
        grantedActions?: ActionCode[];
        queryParams?: Record<string, string>;
        voiceConfigs?: VoiceConfig[];
        decisionConfigs?: DecisionConfig[];
        defaults?: GetDefaultModelsResponse;
        isRealtimeEnabled?: boolean;
        /** Replace the stubs of the same services. */
        providers?: Provider[];
    } = {}
): {
    fixture: ComponentFixture<AiModelsPageComponent>;
    openDialog: ReturnType<typeof vi.fn>;
    runBulkDelete: ReturnType<typeof vi.fn>;
    /** The server's list of decision model configs; the storage that caches it is real. */
    getDecisionConfigs: Mock<() => Observable<DecisionConfig[]>>;
} {
    const openDialog = vi.fn();
    const getDecisionConfigs = vi.fn(() => of(decisionConfigs));
    const runBulkDelete = vi.fn(() => EMPTY);
    const libraryService = {
        providerGroups: signal(
            [ModelTypes.LLM, ModelTypes.EMBEDDING].map((type) =>
                providerGroup(
                    type,
                    models.filter((model) => model.configType === type)
                )
            )
        ),
        loadLlmData: () => of(undefined),
        loadEmbeddingData: () => of(undefined),
    };
    TestBed.configureTestingModule({
        providers: [
            { provide: LLMLibraryService, useValue: libraryService },
            { provide: LlmConfigStorageService, useValue: { configs: signal([LLM_CONFIG]) } },
            { provide: EmbeddingConfigStorageService, useValue: { configs: signal([EMBEDDING_CONFIG]) } },
            {
                provide: OpenAIRealtimeConfigStorageService,
                useValue: realtimeStorageStub(voiceConfigs.filter((config) => config.id === OPENAI_VOICE_CONFIG.id)),
            },
            {
                provide: ElevenLabsRealtimeConfigStorageService,
                useValue: realtimeStorageStub(
                    voiceConfigs.filter((config) => config.id === ELEVENLABS_VOICE_CONFIG.id)
                ),
            },
            {
                provide: GeminiRealtimeConfigStorageService,
                useValue: realtimeStorageStub(voiceConfigs.filter((config) => config.id === GEMINI_VOICE_CONFIG.id)),
            },
            { provide: DecisionConfigService, useValue: { getAll: getDecisionConfigs } },
            { provide: AuthorshipDetailsDialogService, useValue: { open: vi.fn() } },
            { provide: BulkDeleteService, useValue: { run: runBulkDelete } },
            {
                provide: DefaultModelsStorageService,
                useValue: {
                    defaultModels: signal(defaults),
                    loadDefaultModels: () => of(defaults),
                    reloadDefaultModels: () => of(defaults),
                },
            },
            { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            { provide: ConfigService, useValue: { isRealtimeEnabled, apiUrl: '/api/' } },
            // The names of configs in the recycle bin come from the server.
            provideHttpClient(),
            provideHttpClientTesting(),
            { provide: RecycleBinSettingsService, useValue: { retentionDays: signal(30) } },
            { provide: Dialog, useValue: { open: openDialog } },
            {
                provide: PermissionsService,
                useValue: { can: (_resource: ResourceCode, action: ActionCode) => grantedActions.includes(action) },
            },
            {
                provide: ActivatedRoute,
                useValue: { snapshot: { fragment: null, queryParamMap: convertToParamMap(queryParams) } },
            },
            {
                provide: Router,
                useValue: { navigate: () => Promise.resolve(true), lastSuccessfulNavigation: () => null },
            },
            ...providers,
        ],
    });
    TestBed.overrideComponent(AiModelsPageComponent, {
        remove: { imports: [DefaultLlmsSectionComponent] },
        add: { imports: [DefaultLlmsSectionStubComponent] },
    });
    return { fixture: openPage(), openDialog, runBulkDelete, getDecisionConfigs };
}

function openPage(): ComponentFixture<AiModelsPageComponent> {
    const fixture = TestBed.createComponent(AiModelsPageComponent);
    fixture.detectChanges();
    // Sections start collapsed; open each, as clicking its heading does.
    (fixture.nativeElement as HTMLElement)
        .querySelectorAll<HTMLButtonElement>('.section-toggle[aria-expanded="false"]')
        .forEach((toggle) => toggle.click());
    fixture.detectChanges();
    return fixture;
}

function click(fixture: ComponentFixture<AiModelsPageComponent>, element: HTMLElement): void {
    element.click();
    fixture.detectChanges();
}

function tick(fixture: ComponentFixture<AiModelsPageComponent>, model: LlmLibraryModel): void {
    const card = fixture.debugElement
        .queryAll(By.directive(LlmLibraryCardComponent))
        .find((debugElement) => (debugElement.componentInstance as LlmLibraryCardComponent).model() === model)!;
    (card.componentInstance as LlmLibraryCardComponent).selectedChange.emit(true);
    fixture.detectChanges();
}

function decisionSection(fixture: ComponentFixture<AiModelsPageComponent>): HTMLElement {
    return (fixture.nativeElement as HTMLElement)
        .querySelector('[data-test="ai-models-section-toggle-decision"]')!
        .closest<HTMLElement>('.library-section')!;
}

/** Per provider of the Decision section, its cards as "config: model". */
function decisionCards(fixture: ComponentFixture<AiModelsPageComponent>): Record<string, string[]> {
    const text = (parent: Element, selector: string): string => parent.querySelector(selector)!.textContent!.trim();
    return Object.fromEntries(
        Array.from(decisionSection(fixture).querySelectorAll('.provider-group'), (group) => [
            text(group, '.provider-name'),
            Array.from(
                group.querySelectorAll('.llm-card'),
                (card) => `${text(card, '.llm-card__label')}: ${text(card, '.llm-card__name')}`
            ),
        ])
    );
}

/** The configs whose card says they need review, with the reasons it gives. */
function reviewedCards(fixture: ComponentFixture<AiModelsPageComponent>): { config: string; reasons: string }[] {
    return fixture.debugElement.queryAll(By.directive(LlmLibraryCardComponent)).flatMap((card) =>
        card.queryAll(By.css('.llm-card__badge--review')).map((badge) => ({
            config: (card.componentInstance as LlmLibraryCardComponent).model().customName,
            reasons: badge.injector.get(MatTooltip).message,
        }))
    );
}

describe('AiModelsPageComponent', () => {
    it('names the section of decision configs "Decision"', () => {
        const { fixture } = render([]);

        const titles = Array.from(
            (fixture.nativeElement as HTMLElement).querySelectorAll('.library-section .section-title'),
            (title) => title.textContent!.trim()
        );

        expect(titles).toContain('Decision');
    });

    it('marks the decision model config that needs review with its reasons, and counts it in the section', () => {
        const { fixture } = render([], { decisionConfigs: [TYPESAFE_CONFIG, IMPORTED_CONFIG] });

        expect(reviewedCards(fixture)).toEqual([{ config: 'Imported judge', reasons: 'No provider is selected.' }]);
        expect(decisionSection(fixture).querySelector('.section-review')?.textContent).toContain('1');
    });

    it('marks only the voice configs that need review, with their reasons', () => {
        const stale = (config: VoiceConfig, reason: string): VoiceConfig => ({
            ...config,
            needs_review: true,
            review_reasons: [reason],
        });
        const { fixture } = render([], {
            voiceConfigs: [
                stale(OPENAI_VOICE_CONFIG, "Transcription model 'whisper-0' is not available."),
                ELEVENLABS_VOICE_CONFIG,
                stale(GEMINI_VOICE_CONFIG, "Voice model 'gemini-0' is not available."),
            ],
        });

        expect(reviewedCards(fixture)).toEqual([
            { config: 'OpenAI voice', reasons: "Transcription model 'whisper-0' is not available." },
            { config: 'Gemini voice', reasons: "Voice model 'gemini-0' is not available." },
        ]);
    });

    it('marks the configs that came to need review since the page was last open: a blocked model, a deleted key', () => {
        const getLlmConfigs = vi.fn(() => of([LLM_CONFIG]));
        const getEmbeddingConfigs = vi.fn(() => of([EMBEDDING_CONFIG]));
        const { fixture, getDecisionConfigs } = render([], {
            decisionConfigs: [TYPESAFE_CONFIG],
            // The real library and storages, which keep the configs while the page is closed.
            providers: [
                LLMLibraryService,
                LlmConfigStorageService,
                EmbeddingConfigStorageService,
                { provide: LLMConfigService, useValue: { getAllConfigsLLM: getLlmConfigs } },
                { provide: EmbeddingConfigsService, useValue: { getEmbeddingConfigs } },
            ],
        });
        expect(reviewedCards(fixture)).toEqual([]);
        fixture.destroy();
        const blocked = { needs_review: true, review_reasons: ['Model is blocked.'], model_allowed: false };
        getLlmConfigs.mockReturnValue(of([{ ...LLM_CONFIG, ...blocked }]));
        getEmbeddingConfigs.mockReturnValue(of([{ ...EMBEDDING_CONFIG, ...blocked }]));
        getDecisionConfigs.mockReturnValue(
            of([
                decisionConfig({
                    api_key_secret_id: null,
                    needs_review: true,
                    review_reasons: ['No provider key is selected.'],
                }),
            ])
        );

        expect(reviewedCards(openPage())).toEqual([
            { config: 'gpt-4.1-chat', reasons: 'Model is blocked.' },
            { config: 'text-embedding-3', reasons: 'Model is blocked.' },
            { config: 'Jev prod', reasons: 'No provider key is selected.' },
        ]);
    });

    it('shows every decision model config under its provider with its model, and says when it has none', () => {
        const { fixture } = render([], {
            decisionConfigs: [
                TYPESAFE_CONFIG,
                decisionConfig({
                    id: 24,
                    custom_name: 'Sonar judge',
                    provider: 'perplexity',
                    model_name: 'perplexity/sonar',
                }),
                IMPORTED_CONFIG,
            ],
        });

        expect(decisionCards(fixture)).toEqual({
            TypeSafe: ['Jev prod: typesafe/jev-1.14.0'],
            Perplexity: ['Sonar judge: perplexity/sonar'],
            'No provider': ['Imported judge: No model'],
        });
    });

    it('keeps the decision model cards of the provider searched for and hides the others', () => {
        const { fixture } = render([], {
            decisionConfigs: [
                TYPESAFE_CONFIG,
                // Only its provider matches the search.
                decisionConfig({ id: 25, custom_name: 'Edge judge', provider: 'cloudflare', model_name: 'clef' }),
            ],
        });
        const search = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('app-search input')!;

        search.value = 'cloudflare';
        search.dispatchEvent(new Event('input'));
        fixture.detectChanges();

        expect(decisionCards(fixture)).toEqual({ 'Cloudflare Workers AI': ['Edge judge: clef'] });
    });

    it('adds a decision model config in the shared dialog', () => {
        const { fixture, openDialog } = render([], { grantedActions: [ActionCode.Create] });

        click(fixture, decisionSection(fixture).querySelector<HTMLButtonElement>('.section-add button')!);

        expect(openDialog.mock.calls).toEqual([
            [ModelConfigDialogComponent, expect.objectContaining({ data: { kind: 'decision' } })],
        ]);
    });

    it('marks the embedding config the Embedding Model role uses as Default, and not the LLM config sharing its id', () => {
        const llmModel = libraryModel(ModelTypes.LLM, SHARED_ID);
        const embeddingModel = libraryModel(ModelTypes.EMBEDDING, SHARED_ID);
        const { fixture } = render([llmModel, embeddingModel], {
            defaults: { ...NO_DEFAULTS, embedding_config: SHARED_ID },
        });
        const defaultBadge = (model: LlmLibraryModel): DebugElement | null =>
            fixture.debugElement
                .queryAll(By.directive(LlmLibraryCardComponent))
                .find((card) => (card.componentInstance as LlmLibraryCardComponent).model() === model)!
                .query(By.css('.llm-card__badge--default'));

        const marked = defaultBadge(embeddingModel)!;

        expect((marked.nativeElement as HTMLElement).textContent!.trim()).toBe('Default');
        expect(marked.injector.get(MatTooltip).message).toBe('Embedding Model');
        expect(defaultBadge(llmModel)).toBeNull();
    });

    it('bulk-deletes only the ticked cards the Capabilities filter still shows, telling the embedding from the LLM sharing its id', () => {
        const llmModel = libraryModel(ModelTypes.LLM, SHARED_ID);
        const embeddingModel = libraryModel(ModelTypes.EMBEDDING, SHARED_ID);
        const { fixture, runBulkDelete } = render([llmModel, embeddingModel], {
            grantedActions: [ActionCode.Delete],
        });
        const page = fixture.nativeElement as HTMLElement;
        click(fixture, page.querySelector<HTMLButtonElement>('app-bulk-select-dropdown .bulk-select__main')!);
        tick(fixture, llmModel);
        tick(fixture, embeddingModel);

        click(fixture, page.querySelector<HTMLButtonElement>('.filter .selector__btn')!);
        click(
            fixture,
            Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option')).find(
                (option) => option.querySelector('.selector__text')?.textContent?.trim() === 'Embeddings'
            )!
        );
        click(fixture, page.querySelector<HTMLButtonElement>('.header-right > app-button button')!);

        expect(runBulkDelete).toHaveBeenCalledExactlyOnceWith([
            expect.objectContaining({
                target: TestBed.inject(EmbeddingConfigStorageService),
                items: [{ id: SHARED_ID, name: 'text-embedding-3' }],
                recycleBin: MOVES_TO_RECYCLE_BIN,
            }),
        ]);
    });

    it('gives a viewer without create, update or delete rights no create, select, add or edit, even from a deep link', () => {
        const { fixture, openDialog } = render([libraryModel(ModelTypes.LLM, SHARED_ID)], {
            queryParams: { configType: 'decision', configId: String(TYPESAFE_CONFIG.id) },
        });
        const page = fixture.nativeElement as HTMLElement;

        expect(openDialog).not.toHaveBeenCalled();
        expect(page.querySelector('.header-right > .add-button')).toBeNull();
        expect(page.querySelector('app-bulk-select-dropdown')).toBeNull();
        expect(page.querySelector('.section-add')).toBeNull();
    });

    it.each([
        [
            'an LLM config',
            { configType: 'llm', configId: String(SHARED_ID) },
            [[ModelConfigDialogComponent, expect.objectContaining({ data: { kind: 'llm', configId: SHARED_ID } })]],
        ],
        [
            'a decision model config',
            { configType: 'decision', configId: String(TYPESAFE_CONFIG.id) },
            [
                [
                    ModelConfigDialogComponent,
                    expect.objectContaining({ data: { kind: 'decision', configId: TYPESAFE_CONFIG.id } }),
                ],
            ],
        ],
        [
            'an OpenAI voice config',
            { configType: 'openai-voice', configId: String(OPENAI_VOICE_CONFIG.id) },
            [
                [
                    RealtimeConfigDialogComponent,
                    expect.objectContaining({ data: { config: OPENAI_VOICE_CONFIG, provider: 'openai' } }),
                ],
            ],
        ],
        [
            'an ElevenLabs voice config',
            { configType: 'elevenlabs-voice', configId: String(ELEVENLABS_VOICE_CONFIG.id) },
            [
                [
                    RealtimeConfigDialogComponent,
                    expect.objectContaining({ data: { config: ELEVENLABS_VOICE_CONFIG, provider: 'elevenlabs' } }),
                ],
            ],
        ],
        [
            'a Gemini voice config',
            { configType: 'gemini-voice', configId: String(GEMINI_VOICE_CONFIG.id) },
            [
                [
                    RealtimeConfigDialogComponent,
                    expect.objectContaining({ data: { config: GEMINI_VOICE_CONFIG, provider: 'gemini' } }),
                ],
            ],
        ],
        [
            'an embedding config sharing an LLM config id',
            { configType: 'embedding', configId: String(SHARED_ID) },
            [
                [
                    ModelConfigDialogComponent,
                    expect.objectContaining({ data: { kind: 'embedding', configId: SHARED_ID } }),
                ],
            ],
        ],
        ['an id of another config type', { configType: 'decision', configId: String(SHARED_ID) }, []],
        ['an unknown id', { configType: 'llm', configId: '999' }, []],
        ['an unknown config type', { configType: 'transcription', configId: String(SHARED_ID) }, []],
        ['a config type named after an Object member', { configType: 'constructor', configId: String(SHARED_ID) }, []],
    ])('opens the deep-linked config for an editor: %s', (_case, queryParams, expectedCalls) => {
        const { openDialog } = render(
            [libraryModel(ModelTypes.LLM, SHARED_ID), libraryModel(ModelTypes.EMBEDDING, SHARED_ID)],
            { grantedActions: [ActionCode.Update], queryParams, voiceConfigs: VOICE_CONFIGS }
        );

        expect(openDialog.mock.calls).toEqual(expectedCalls);
    });

    it.each([
        ['a voice config', ELEVENLABS_VOICE_CONFIG, ElevenLabsRealtimeConfigStorageService],
        ['a decision model config', LLM_BACKED_CONFIG, DecisionConfigStorageService],
    ])(
        "moves only %s to the recycle bin from its own storage with the card's Delete button",
        (_case, config, storage) => {
            const { fixture, runBulkDelete } = render([], {
                voiceConfigs: VOICE_CONFIGS,
                decisionConfigs: [TYPESAFE_CONFIG, LLM_BACKED_CONFIG],
                grantedActions: [ActionCode.Delete],
            });

            click(
                fixture,
                (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
                    `button[aria-label="Delete ${config.custom_name}"]`
                )!
            );

            expect(runBulkDelete).toHaveBeenCalledExactlyOnceWith([
                expect.objectContaining({
                    target: TestBed.inject<unknown>(storage),
                    items: [{ id: config.id, name: config.custom_name }],
                    recycleBin: MOVES_TO_RECYCLE_BIN,
                }),
            ]);
        }
    );

    it.each([
        { change: 'deleted', button: 'Delete', reason: 'Linked LLM configuration "llm-3": It is in the recycle bin.' },
        { change: 'edited', button: 'Edit', reason: 'Linked LLM configuration "llm-3": Deprecated model.' },
    ])(
        'shows what the server now says of a decision model config once its linked LLM config is $change',
        (testCase) => {
            const { fixture, openDialog, runBulkDelete, getDecisionConfigs } = render(
                [libraryModel(ModelTypes.LLM, SHARED_ID)],
                { decisionConfigs: [LLM_BACKED_CONFIG], grantedActions: [ActionCode.Update, ActionCode.Delete] }
            );
            openDialog.mockReturnValue({ closed: of(true) });
            runBulkDelete.mockReturnValue(
                of([{ group: { target: TestBed.inject(LlmConfigStorageService) }, response: { deleted_count: 1 } }])
            );
            getDecisionConfigs.mockReturnValue(
                of([{ ...LLM_BACKED_CONFIG, needs_review: true, review_reasons: [testCase.reason] }])
            );

            click(
                fixture,
                (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
                    `button[aria-label="${testCase.button} llm-${SHARED_ID}"]`
                )!
            );

            expect(reviewedCards(fixture)).toEqual([{ config: 'Judge', reasons: testCase.reason }]);
        }
    );

    it.each([
        { voice: true, shown: true },
        { voice: false, shown: false },
    ])(
        'shows the Voice section, filter and Create model kind, and loads voice configs, only while voice is on (voice on: $voice)',
        ({ voice, shown }) => {
            const { fixture } = render([libraryModel(ModelTypes.LLM, SHARED_ID)], {
                voiceConfigs: VOICE_CONFIGS,
                isRealtimeEnabled: voice,
                grantedActions: [ActionCode.Create],
            });
            const page = fixture.nativeElement as HTMLElement;
            const text = (element: Element): string => element.textContent!.replace(/\s+/g, ' ').trim();
            const voiceStorages = [
                OpenAIRealtimeConfigStorageService,
                ElevenLabsRealtimeConfigStorageService,
                GeminiRealtimeConfigStorageService,
            ].map((storage) => TestBed.inject<unknown>(storage) as { getAllConfigs: ReturnType<typeof vi.fn> });

            const sectionHeadings = Array.from(page.querySelectorAll('h1, h2, h3, h4, h5, h6')).map(text);
            click(
                fixture,
                Array.from(page.querySelectorAll('button')).find((button) => text(button) === 'All capabilities')!
            );
            const filterOptions = Array.from(
                TestBed.inject(OverlayContainer).getContainerElement().querySelectorAll('button')
            ).map(text);
            click(fixture, page.querySelector<HTMLButtonElement>('.add-button')!);
            const createKinds = Array.from(
                TestBed.inject(OverlayContainer)
                    .getContainerElement()
                    .querySelectorAll('[data-test^="ai-models-create-menu-item-"]'),
                (item) => item.getAttribute('data-test')!.replace('ai-models-create-menu-item-', '')
            );

            expect(sectionHeadings.some((heading) => heading.startsWith('Voice'))).toBe(shown);
            expect(createKinds).toContain('llm');
            expect(createKinds.includes('voice')).toBe(shown);
            expect(filterOptions).toContain('LLM');
            expect(filterOptions.includes('Voice')).toBe(shown);
            expect(voiceStorages.every((storage) => storage.getAllConfigs.mock.calls.length > 0)).toBe(shown);
            expect(voiceStorages.some((storage) => storage.getAllConfigs.mock.calls.length > 0)).toBe(shown);
        }
    );
});
