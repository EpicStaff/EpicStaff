import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, Router } from '@angular/router';
import {
    BulkDeleteResponse,
    EmbeddingConfig,
    GetDefaultModelsResponse,
    GetLlmConfigRequest,
    LlmLibraryModel,
    LlmLibraryProviderGroup,
    ModelTypes,
} from '@shared/models';
import { DecisionConfigStorageService, LLMLibraryService } from '@shared/services';
import { of } from 'rxjs';

import { AI_MODELS_DEFAULTS_FRAGMENT } from '../../../../core/guards/settings.guard';
import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { ElevenLabsRealtimeConfigStorageService } from '../../services/llms/elevenlabs-realtime-config-storage.service';
import { GeminiRealtimeConfigStorageService } from '../../services/llms/gemini-realtime-config-storage.service';
import { OpenAIRealtimeConfigStorageService } from '../../services/llms/openai-realtime-config-storage.service';
import { AiModelsPageComponent } from './ai-models-page.component';

/*
 * A deleted config moves to the recycle bin and stays linked as a default role: the Default Models section must keep
 * the role and say where its config went. The page, the Default Models section and the LLM, embedding,
 * default-models and bulk-delete services are real; only the backend answers through `HttpTestingController`.
 */

const API_URL = '/api/';
const DEFAULT_MODELS_URL = `${API_URL}default-models/`;
const LLM_CONFIGS_URL = `${API_URL}llm-configs/`;
const EMBEDDING_CONFIGS_URL = `${API_URL}embedding-configs/`;

const LLM_ID = 3;
const EMBEDDING_ID = 4;

const LLM_CONFIG = {
    id: LLM_ID,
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
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
} satisfies GetLlmConfigRequest;

const EMBEDDING_CONFIG = {
    id: EMBEDDING_ID,
    custom_name: 'text-embedding-3',
    model: 20,
    provider: 'openai',
    model_name: 'text-embedding-3-small',
    parameters: {},
    connection: {},
    needs_review: false,
    review_reasons: [],
    model_allowed: true,
    api_key_secret_id: null,
    is_visible: true,
    extra_headers: {},
    created_at: '2026-04-01T08:00:00Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
} satisfies EmbeddingConfig;

const BINNED_LLM = 'gpt-4.1-chat (in the recycle bin)';
const BINNED_EMBEDDING = 'text-embedding-3 (in the recycle bin)';

const NO_DEFAULTS: GetDefaultModelsResponse = {
    id: 1,
    agent_llm_config: null,
    flow_assistant_llm_config: null,
    cdt_llm_config: null,
    embedding_config: null,
};

const LLM_DEFAULTS: GetDefaultModelsResponse = {
    ...NO_DEFAULTS,
    agent_llm_config: LLM_ID,
    flow_assistant_llm_config: LLM_ID,
    cdt_llm_config: LLM_ID,
};
const EMBEDDING_DEFAULTS: GetDefaultModelsResponse = { ...NO_DEFAULTS, embedding_config: EMBEDDING_ID };
const ALL_DEFAULTS: GetDefaultModelsResponse = { ...LLM_DEFAULTS, embedding_config: EMBEDDING_ID };

function libraryModel(configType: ModelTypes, id: number, customName: string): LlmLibraryModel {
    return {
        id,
        customName,
        modelName: customName,
        tags: [],
        temperature: null,
        usedByCount: null,
        configType,
        needsReview: false,
        reviewReasons: [],
    };
}

const LLM_CARD = libraryModel(ModelTypes.LLM, LLM_ID, LLM_CONFIG.custom_name);
const EMBEDDING_CARD = libraryModel(ModelTypes.EMBEDDING, EMBEDDING_ID, EMBEDDING_CONFIG.custom_name);

function providerGroup(configType: ModelTypes, model: LlmLibraryModel): LlmLibraryProviderGroup {
    return {
        id: `openai-${configType}`,
        providerName: 'openai',
        providerIconPath: 'openai',
        models: [model],
        configType,
    };
}

function bulkDeleteResponse(ids: number[], overrides: Partial<BulkDeleteResponse> = {}): BulkDeleteResponse {
    return {
        dry_run: false,
        deleted_count: ids.length,
        deleted_ids: ids,
        deletable_ids: ids,
        not_found_ids: [],
        skipped: [],
        usage: {},
        ...overrides,
    };
}

function emptyConfigStorage(): object {
    return { configs: signal([]), getAllConfigs: () => of([]) };
}

// The header buttons and the selects observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('AiModelsPageComponent Default Models after a delete', () => {
    let fixture: ComponentFixture<AiModelsPageComponent>;
    let element: HTMLElement;
    let backend: HttpTestingController;

    function render(defaults: GetDefaultModelsResponse): void {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                {
                    // The library cards are built from the provider catalog, which is not under test here.
                    provide: LLMLibraryService,
                    useValue: {
                        providerGroups: signal([
                            providerGroup(ModelTypes.LLM, LLM_CARD),
                            providerGroup(ModelTypes.EMBEDDING, EMBEDDING_CARD),
                        ]),
                        loadLlmData: () => of(undefined),
                        loadEmbeddingData: () => of(undefined),
                    },
                },
                { provide: OpenAIRealtimeConfigStorageService, useValue: emptyConfigStorage() },
                { provide: ElevenLabsRealtimeConfigStorageService, useValue: emptyConfigStorage() },
                { provide: GeminiRealtimeConfigStorageService, useValue: emptyConfigStorage() },
                { provide: DecisionConfigStorageService, useValue: emptyConfigStorage() },
                { provide: PermissionsService, useValue: { can: () => true } },
                { provide: ToastService, useValue: { success: vi.fn(), warning: vi.fn(), error: vi.fn() } },
                {
                    provide: ActivatedRoute,
                    useValue: {
                        snapshot: { fragment: AI_MODELS_DEFAULTS_FRAGMENT, queryParamMap: convertToParamMap({}) },
                    },
                },
                {
                    provide: Router,
                    useValue: { navigate: () => Promise.resolve(true), lastSuccessfulNavigation: () => null },
                },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(AiModelsPageComponent);
        element = fixture.nativeElement as HTMLElement;
        fixture.detectChanges();
        backend.expectOne({ method: 'GET', url: DEFAULT_MODELS_URL }).flush(defaults);
        fixture.detectChanges();
        backend
            .expectOne({ method: 'GET', url: `${API_URL}recycle-bin/settings/` })
            .flush({ enabled: true, retention_days: 30 });
        // Nothing is in the recycle bin yet.
        for (const request of backend.match((req) => /-configs\/recycle-bin\/$/.test(req.url))) {
            request.flush({ count: 0, next: null, previous: null, results: [] });
        }
        // The Default Models section loads the configs its selects offer.
        for (const request of backend.match((req) => req.method === 'GET' && req.url.startsWith(LLM_CONFIGS_URL))) {
            request.flush({ count: 1, next: null, previous: null, results: [LLM_CONFIG] });
        }
        for (const request of backend.match(
            (req) => req.method === 'GET' && req.url.startsWith(EMBEDDING_CONFIGS_URL)
        )) {
            request.flush({ count: 1, next: null, previous: null, results: [EMBEDDING_CONFIG] });
        }
        fixture.detectChanges();
        for (const toggle of element.querySelectorAll<HTMLButtonElement>(
            '.section-toggle[aria-expanded="false"]:not([aria-controls="ai-models-section-defaults"])'
        )) {
            toggle.click();
        }
        fixture.detectChanges();
    }

    afterEach(() => {
        // Icons load their SVGs through the same client; they are not the backend under test.
        backend.match((req) => req.url.startsWith('assets/'));
        backend.verify();
        vi.unstubAllGlobals();
    });

    /** "Default Models", then the count of assigned roles of all of them. */
    function defaultsHeading(): string {
        const toggle = element.querySelector('[aria-controls="ai-models-section-defaults"]')!;
        return Array.from(toggle.querySelectorAll('.section-title, .section-count, .section-providers'), (part) =>
            part.textContent!.trim()
        ).join(' ');
    }

    function activeDefaultCards(): string[] {
        return Array.from(element.querySelectorAll('.default-llms-card--active .default-llms-card__title'), (title) =>
            title.textContent!.trim()
        );
    }

    /** What the picker of each assigned role shows as its config. */
    function assignedConfigs(): string[] {
        return Array.from(element.querySelectorAll('.default-llms-card--active .selected-model .model-name'), (name) =>
            name.textContent!.trim()
        );
    }

    function libraryCard(name: string): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('[data-test="llm-library-card"]')).find(
            (card) => card.querySelector('.llm-card__label')!.textContent!.trim() === name
        )!;
    }

    function deleteFromCard(name: string): void {
        element.querySelector<HTMLButtonElement>(`button[aria-label="Delete ${name}"]`)!.click();
        fixture.detectChanges();
    }

    function deleteSelected(names: string[]): void {
        element.querySelector<HTMLButtonElement>('[data-test="ai-models-select-control"] button')!.click();
        fixture.detectChanges();
        for (const name of names) {
            libraryCard(name).click();
            fixture.detectChanges();
        }
        element.querySelector<HTMLButtonElement>('[data-test="ai-models-delete-selected-button"] button')!.click();
        fixture.detectChanges();
    }

    function bulkDeleteRequest(url: string, dryRun: boolean): TestRequest {
        return backend.expectOne(
            (req) =>
                req.method === 'POST' &&
                req.url === `${url}bulk-delete/` &&
                (req.params.get('dry_run') === 'true') === dryRun
        );
    }

    /** Answers each dry run, confirms the dialog, and answers each real delete with `answer`. */
    function confirmDelete(
        deletes: { url: string; ids: number[] }[],
        answer: (request: TestRequest, ids: number[]) => void
    ): void {
        for (const { url, ids } of deletes) {
            bulkDeleteRequest(url, true).flush(bulkDeleteResponse([], { dry_run: true, deletable_ids: ids }));
        }
        // The dialog is attached to the application, not to the page fixture.
        TestBed.tick();
        TestBed.inject(OverlayContainer)
            .getContainerElement()
            .querySelector<HTMLButtonElement>('[data-test="bulk-delete-dialog-confirm-button"] button')!
            .click();
        fixture.detectChanges();
        for (const { url, ids } of deletes) {
            answer(bulkDeleteRequest(url, false), ids);
        }
        fixture.detectChanges();
    }

    describe.each([
        {
            path: 'the Delete button of an LLM card',
            defaults: LLM_DEFAULTS,
            assigned: 3,
            act: () => deleteFromCard(LLM_CARD.customName),
            deletes: [{ url: LLM_CONFIGS_URL, ids: [LLM_ID] }],
            shown: [BINNED_LLM, BINNED_LLM, BINNED_LLM],
        },
        {
            path: 'the Delete button of an embedding card',
            defaults: EMBEDDING_DEFAULTS,
            assigned: 1,
            act: () => deleteFromCard(EMBEDDING_CARD.customName),
            deletes: [{ url: EMBEDDING_CONFIGS_URL, ids: [EMBEDDING_ID] }],
            shown: [BINNED_EMBEDDING],
        },
        {
            path: 'the bulk Delete of the selected LLM and embedding cards',
            defaults: ALL_DEFAULTS,
            assigned: 4,
            act: () => deleteSelected([LLM_CARD.customName, EMBEDDING_CARD.customName]),
            deletes: [
                { url: LLM_CONFIGS_URL, ids: [LLM_ID] },
                { url: EMBEDDING_CONFIGS_URL, ids: [EMBEDDING_ID] },
            ],
            shown: [BINNED_LLM, BINNED_LLM, BINNED_LLM, BINNED_EMBEDDING],
        },
    ])('through $path', ({ defaults, assigned, act, deletes, shown }) => {
        it('keeps the roles assigned and says their config is in the recycle bin', async () => {
            render(defaults);
            // The selects take their value a tick after the defaults arrive.
            await fixture.whenStable();

            act();
            confirmDelete(deletes, (request, ids) => request.flush(bulkDeleteResponse(ids)));

            expect(defaultsHeading()).toBe(`Default Models ${assigned} of 4 roles assigned`);
            expect(activeDefaultCards()).toHaveLength(assigned);
            expect(assignedConfigs()).toEqual(shown);
        });
    });

    it('does not say so of a config the server refused to delete', async () => {
        render(LLM_DEFAULTS);
        await fixture.whenStable();

        deleteFromCard(LLM_CARD.customName);
        confirmDelete([{ url: LLM_CONFIGS_URL, ids: [LLM_ID] }], (request) =>
            request.flush(bulkDeleteResponse([], { skipped: [{ id: LLM_ID, reason: 'in_use_restricted' }] }))
        );

        expect(assignedConfigs()).toEqual(['gpt-4.1', 'gpt-4.1', 'gpt-4.1']);
    });
});
