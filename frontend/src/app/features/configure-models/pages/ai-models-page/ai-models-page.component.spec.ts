import { Dialog } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { Component, DebugElement, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import { AuthorshipDetailsDialogService, ModelConfigDialogComponent } from '@shared/components';
import {
    ActionCode,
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
    SystemOneConfig,
    UserSummary,
} from '@shared/models';
import {
    BulkDeleteService,
    DefaultModelsStorageService,
    EmbeddingConfigStorageService,
    LlmConfigStorageService,
    LLMLibraryService,
    SystemOneConfigStorageService,
} from '@shared/services';
import { EMPTY, of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { DefaultLlmsSectionComponent } from '../../components/default-llms-section/default-llms-section.component';
import { LlmLibraryCardComponent } from '../../components/llm-library-card/llm-library-card.component';
import { RealtimeConfigDialogComponent } from '../../components/realtime-config-dialog/realtime-config-dialog.component';
import { SystemOneConfigDialogComponent } from '../../components/system-one-config-dialog/system-one-config-dialog.component';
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

const TYPESAFE_CONFIG: SystemOneConfig = {
    id: 21,
    custom_name: 'Jev prod',
    provider: 'typesafe',
    model_name: 'jev-1.14.0',
    api_key_secret_id: 5,
    llm_config: null,
    created_at: '2026-10-01T10:00:00Z',
    created_by: OWNER,
    last_edited_by: null,
    last_edited_at: null,
};

const LLM_BACKED_CONFIG: SystemOneConfig = {
    ...TYPESAFE_CONFIG,
    id: 22,
    custom_name: 'Judge',
    provider: 'llm',
    model_name: null,
    api_key_secret_id: null,
    llm_config: SHARED_ID,
};

const OPENAI_VOICE_CONFIG: OpenAIRealtimeConfig = {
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
        systemOneConfigs = [TYPESAFE_CONFIG],
        defaults = NO_DEFAULTS,
        isRealtimeEnabled = true,
    }: {
        grantedActions?: ActionCode[];
        queryParams?: Record<string, string>;
        voiceConfigs?: VoiceConfig[];
        systemOneConfigs?: SystemOneConfig[];
        defaults?: GetDefaultModelsResponse;
        isRealtimeEnabled?: boolean;
    } = {}
): {
    fixture: ComponentFixture<AiModelsPageComponent>;
    openDialog: ReturnType<typeof vi.fn>;
    runBulkDelete: ReturnType<typeof vi.fn>;
} {
    const openDialog = vi.fn();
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
                useValue: realtimeStorageStub(voiceConfigs.filter((config) => config === OPENAI_VOICE_CONFIG)),
            },
            {
                provide: ElevenLabsRealtimeConfigStorageService,
                useValue: realtimeStorageStub(voiceConfigs.filter((config) => config === ELEVENLABS_VOICE_CONFIG)),
            },
            {
                provide: GeminiRealtimeConfigStorageService,
                useValue: realtimeStorageStub(voiceConfigs.filter((config) => config === GEMINI_VOICE_CONFIG)),
            },
            {
                provide: SystemOneConfigStorageService,
                useValue: { configs: signal(systemOneConfigs), getAllConfigs: vi.fn(() => of(systemOneConfigs)) },
            },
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
            { provide: ConfigService, useValue: { isRealtimeEnabled } },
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
        ],
    });
    TestBed.overrideComponent(AiModelsPageComponent, {
        remove: { imports: [DefaultLlmsSectionComponent] },
        add: { imports: [DefaultLlmsSectionStubComponent] },
    });
    const fixture = TestBed.createComponent(AiModelsPageComponent);
    fixture.detectChanges();
    // Sections start collapsed; open each, as clicking its heading does.
    (fixture.nativeElement as HTMLElement)
        .querySelectorAll<HTMLButtonElement>('.section-toggle[aria-expanded="false"]')
        .forEach((toggle) => toggle.click());
    fixture.detectChanges();
    return { fixture, openDialog, runBulkDelete };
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

describe('AiModelsPageComponent', () => {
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
            }),
        ]);
    });

    it('gives a viewer without create, update or delete rights no create, select, add or edit, even from a deep link', () => {
        const { fixture, openDialog } = render([libraryModel(ModelTypes.LLM, SHARED_ID)], {
            queryParams: { configType: 'system-one', configId: String(TYPESAFE_CONFIG.id) },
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
            'a System One config',
            { configType: 'system-one', configId: String(TYPESAFE_CONFIG.id) },
            [[SystemOneConfigDialogComponent, expect.objectContaining({ data: { config: TYPESAFE_CONFIG } })]],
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
        ['an id of another config type', { configType: 'system-one', configId: String(SHARED_ID) }, []],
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
        ['a System One config', LLM_BACKED_CONFIG, SystemOneConfigStorageService],
    ])("deletes only %s from its own storage with the card's Delete button", (_case, config, storage) => {
        const { fixture, runBulkDelete } = render([], {
            voiceConfigs: VOICE_CONFIGS,
            systemOneConfigs: [TYPESAFE_CONFIG, LLM_BACKED_CONFIG],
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
            }),
        ]);
    });

    it('reloads System One configs after an LLM config is deleted, since the server clears their link to it', () => {
        const { fixture, runBulkDelete } = render([libraryModel(ModelTypes.LLM, SHARED_ID)], {
            systemOneConfigs: [LLM_BACKED_CONFIG],
            grantedActions: [ActionCode.Delete],
        });
        const systemOneStorage = TestBed.inject(SystemOneConfigStorageService);
        runBulkDelete.mockReturnValueOnce(
            of([{ group: { target: TestBed.inject(LlmConfigStorageService) }, response: { deleted_count: 1 } }])
        );
        vi.mocked(systemOneStorage.getAllConfigs).mockClear();

        click(
            fixture,
            (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
                `button[aria-label="Delete llm-${SHARED_ID}"]`
            )!
        );

        expect(systemOneStorage.getAllConfigs).toHaveBeenCalledExactlyOnceWith(true);
    });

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
