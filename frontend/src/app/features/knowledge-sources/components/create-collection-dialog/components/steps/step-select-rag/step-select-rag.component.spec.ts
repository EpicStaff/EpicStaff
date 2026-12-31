// Pins how the "Select RAG" step fills the Embedder with the organization's default embedding model configuration:
// through the DOM, with the backend behind HttpTestingController. Both wizards (a new collection and "Update RAG in
// Collection") open this step for a new RAG; create-collection-dialog.component.spec.ts pins that both preselect.
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetDefaultModelsResponse } from '@shared/models';
import { DefaultModelsStorageService, EmbeddingConfigStorageService } from '@shared/services';

import { PermissionsService } from '../../../../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../../../../services/config';
import { ToastService } from '../../../../../../../services/notifications';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../../../../models/collection.model';
import { StepSelectRagComponent } from './step-select-rag.component';

const COLLECTION: CreateCollectionDtoResponse = {
    collection_id: 1,
    collection_name: 'Docs',
    description: '',
    status: CollectionStatus.COMPLETED,
    document_count: 1,
    rag_configurations: [],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: null,
};

const EMBEDDING_CONFIGS = [
    { id: 5, custom_name: 'Small embedder', model_name: 'text-embedding-3-small', provider: 'openai' },
    { id: 6, custom_name: 'Large embedder', model_name: 'text-embedding-3-large', provider: 'openai' },
];

/** What the Embedder shows for each config: its model name first, then the config name. */
const SMALL_EMBEDDER = ['text-embedding-3-small', 'Small embedder'];
const LARGE_EMBEDDER = ['text-embedding-3-large', 'Large embedder'];

/** What the Embedder shows while nothing is selected. */
const EMPTY_EMBEDDER = ['Select embedding model'];

function defaultsWithEmbedder(embeddingConfigId: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: 30,
        flow_assistant_llm_config: null,
        cdt_llm_config: null,
        embedding_config: embeddingConfigId,
    };
}

// The selector's overflow tooltips observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('StepSelectRagComponent default embedder of a new RAG', () => {
    let fixture: ComponentFixture<StepSelectRagComponent>;
    let backend: HttpTestingController;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            imports: [StepSelectRagComponent],
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: ToastService, useValue: { error: vi.fn() } },
                // The selector's "create model" button is not part of these behaviours.
                { provide: PermissionsService, useValue: { can: () => false, canAny: () => false } },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
    });

    /** Opens the step for a new RAG. */
    function openStep(): void {
        fixture = TestBed.createComponent(StepSelectRagComponent);
        fixture.componentRef.setInput('collection', COLLECTION);
        fixture.detectChanges();
    }

    afterEach(() => {
        // The selector asks for the names of binned configs, which these tests are not about.
        backend.match((request) => request.url === '/api/embedding-configs/recycle-bin/');
        // Also proves the step sends nothing else: one embedding list, shared with the selector, and no LLM list.
        backend.verify();
        vi.unstubAllGlobals();
    });

    function page<T>(results: T[]): object {
        return { count: results.length, next: null, previous: null, results };
    }

    function embeddingConfigsRequest(): TestRequest {
        return backend.expectOne({ method: 'GET', url: '/api/embedding-configs/?limit=1000' });
    }

    function defaultsRequest(): TestRequest {
        return backend.expectOne({ method: 'GET', url: '/api/default-models/' });
    }

    function embedderTrigger(): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(
            '[data-test="create-collection-embedder-select"] button'
        )!;
    }

    /** The Embedder's shown names once the form control has written its value (ngModel writes it asynchronously). */
    async function embedderNames(): Promise<string[]> {
        fixture.detectChanges();
        await fixture.whenStable();
        fixture.detectChanges();
        return Array.from(embedderTrigger().querySelectorAll('.model-name, .custom-name, .placeholder-text'), (name) =>
            name.textContent!.trim()
        );
    }

    function pickEmbedder(configName: string): void {
        embedderTrigger().click();
        fixture.detectChanges();
        const option = Array.from(
            TestBed.inject(OverlayContainer)
                .getContainerElement()
                .querySelectorAll<HTMLElement>('[data-test="llm-model-selector-option"]')
        ).find((candidate) => candidate.querySelector('.custom-name')?.textContent?.trim() === configName);
        expect(option, `option "${configName}"`).toBeDefined();
        option!.querySelector('button')!.click();
        fixture.detectChanges();
    }

    /** Opens the Embedder and presses its Clear. */
    function clearEmbedder(): void {
        embedderTrigger().click();
        fixture.detectChanges();
        TestBed.inject(OverlayContainer)
            .getContainerElement()
            .querySelector<HTMLElement>('.dropdown-footer button')!
            .click();
        fixture.detectChanges();
    }

    /** What the selector's "+ Create embedding model" dialog does on save: the new config joins the shared list. */
    function createEmbeddingConfigElsewhere(): void {
        TestBed.inject(EmbeddingConfigStorageService)
            .createConfig({ custom_name: 'New embedder', model: 1 } as never)
            .subscribe();
        backend
            .expectOne({ method: 'POST', url: '/api/embedding-configs/' })
            .flush({ id: 7, custom_name: 'New embedder', model_name: 'text-embedding-new', provider: 'openai' });
    }

    /** Another page fetches one config by id; it is merged into the shared list. */
    function fetchEmbeddingConfigElsewhere(): void {
        TestBed.inject(EmbeddingConfigStorageService).getConfigById(7).subscribe();
        backend
            .expectOne({ method: 'GET', url: '/api/embedding-configs/7/' })
            .flush({ id: 7, custom_name: 'Fetched embedder', model_name: 'text-embedding-new', provider: 'openai' });
    }

    it.each([
        ['the defaults arrive before the embedding configs', ['defaults', 'configs']],
        ['the embedding configs arrive before the defaults', ['configs', 'defaults']],
    ])('shows the default embedder when %s', async (_order, responses) => {
        openStep();
        const configs = embeddingConfigsRequest();
        const defaults = defaultsRequest();
        for (const response of responses) {
            if (response === 'defaults') defaults.flush(defaultsWithEmbedder(6));
            else configs.flush(page(EMBEDDING_CONFIGS));
            fixture.detectChanges();
        }

        expect(await embedderNames()).toEqual(LARGE_EMBEDDER);
    });

    it('keeps the embedder the user picked before the defaults arrived', async () => {
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
        fixture.detectChanges();
        pickEmbedder('Small embedder');

        defaultsRequest().flush(defaultsWithEmbedder(6));

        expect(await embedderNames()).toEqual(SMALL_EMBEDDER);
    });

    it('shows the default the server answers now, not an older one the app still holds', async () => {
        // The defaults page of this session stored "Small embedder" as the default; it has changed since.
        TestBed.inject(DefaultModelsStorageService).updateModelsInStorage(defaultsWithEmbedder(5));
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
        fixture.detectChanges();

        defaultsRequest().flush(defaultsWithEmbedder(6));

        expect(await embedderNames()).toEqual(LARGE_EMBEDDER);
    });

    it.each<[string, (request: TestRequest) => void]>([
        ['there is no default embedder', (request) => request.flush(defaultsWithEmbedder(null))],
        ['the default embedder is no longer in the list', (request) => request.flush(defaultsWithEmbedder(99))],
        [
            'loading the defaults fails',
            (request) => request.flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' }),
        ],
    ])('leaves the embedder empty when %s', async (_case, answerDefaults) => {
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));

        answerDefaults(defaultsRequest());

        expect(await embedderNames()).toEqual(EMPTY_EMBEDDER);
        // What the wizard receives: no embedder, so Next stays disabled (a deleted id would show empty yet enable it).
        expect(fixture.componentInstance.selectedEmbedder()).toBeNull();
    });

    it.each([
        ['a new config is created from the selector', createEmbeddingConfigElsewhere],
        ['a config is fetched into the shared list', fetchEmbeddingConfigElsewhere],
    ])('keeps a cleared embedder empty when %s', async (_case, changeSharedList) => {
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
        defaultsRequest().flush(defaultsWithEmbedder(6));
        expect(await embedderNames()).toEqual(LARGE_EMBEDDER);
        clearEmbedder();

        changeSharedList();

        expect(await embedderNames()).toEqual(EMPTY_EMBEDDER);
        expect(fixture.componentInstance.selectedEmbedder()).toBeNull();
    });

    // The default (id 7) is in the shared list the selector shows, but not in the list the step itself reloaded.
    it.each<[string, () => void]>([
        [
            'an earlier page cached it and it has been deleted since',
            () => {
                TestBed.inject(EmbeddingConfigStorageService).getAllConfigs().subscribe();
                embeddingConfigsRequest().flush(
                    page([
                        ...EMBEDDING_CONFIGS,
                        {
                            id: 7,
                            custom_name: 'Deleted embedder',
                            model_name: 'text-embedding-old',
                            provider: 'openai',
                        },
                    ])
                );
                openStep();
                const configs = embeddingConfigsRequest();
                // The defaults answer while the step's own reload is still pending.
                defaultsRequest().flush(defaultsWithEmbedder(7));
                fixture.detectChanges();
                configs.flush(page(EMBEDDING_CONFIGS));
            },
        ],
        [
            'it is fetched into the shared list after the reload',
            () => {
                openStep();
                embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
                defaultsRequest().flush(defaultsWithEmbedder(7));
                fixture.detectChanges();
                fetchEmbeddingConfigElsewhere();
            },
        ],
    ])("does not preselect a default missing from the step's own reload when %s", async (_case, openAndAnswer) => {
        openAndAnswer();

        expect(await embedderNames()).toEqual(EMPTY_EMBEDDER);
        expect(fixture.componentInstance.selectedEmbedder()).toBeNull();
    });

    it('tells the user when the embedding configs cannot be loaded', async () => {
        openStep();
        defaultsRequest().flush(defaultsWithEmbedder(6));

        embeddingConfigsRequest().flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' });
        // An error nobody handles would surface on a later macrotask and fail the run.
        await new Promise((resolve) => setTimeout(resolve));

        expect(TestBed.inject(ToastService).error).toHaveBeenCalledWith(
            'Failed to load embedding model configurations.'
        );
        expect(await embedderNames()).toEqual(EMPTY_EMBEDDER);
    });
});
