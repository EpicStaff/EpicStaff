// Pins how the "Select RAG" step of a new collection fills the Embedder with the organization's default embedding
// model configuration: through the DOM, with the backend behind HttpTestingController. The update wizard of an
// existing collection, which asks for no preselect, is pinned in create-collection-dialog.component.spec.ts.
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { GetDefaultModelsResponse } from '@shared/models';
import { DefaultModelsStorageService } from '@shared/services';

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
    { id: 5, custom_name: 'Small embedder' },
    { id: 6, custom_name: 'Large embedder' },
];

function defaultsWithEmbedder(embeddingConfigId: number | null): GetDefaultModelsResponse {
    return {
        id: 1,
        agent_llm_config: 30,
        flow_assistant_llm_config: null,
        cdt_llm_config: null,
        embedding_config: embeddingConfigId,
        voice_llm_config: null,
        transcription_llm_config: null,
    };
}

/** What the Embedder shows while nothing is selected. */
const EMPTY_EMBEDDER = 'Select option';

// The select's overflow tooltips observe their size; jsdom has no ResizeObserver.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

describe('StepSelectRagComponent default embedder of a new collection', () => {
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
            ],
        });
        backend = TestBed.inject(HttpTestingController);
    });

    /** Opens the step of a new collection. */
    function openStep(): void {
        fixture = TestBed.createComponent(StepSelectRagComponent);
        fixture.componentRef.setInput('collection', COLLECTION);
        fixture.componentRef.setInput('preselectDefaultEmbedder', true);
        fixture.detectChanges();
        // The AI Model list is not part of these behaviours.
        backend.expectOne((request) => request.url === '/api/llm-configs/').flush(page([]));
    }

    afterEach(() => {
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

    function embedderText(): string {
        fixture.detectChanges();
        return (fixture.nativeElement as HTMLElement)
            .querySelector('[data-test="create-collection-embedder-select"] .selector__text')!
            .textContent!.trim();
    }

    function pickEmbedder(name: string): void {
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLButtonElement>(
                '[data-test="create-collection-embedder-select"] [data-test="select-trigger"]'
            )!
            .click();
        fixture.detectChanges();
        const option = Array.from(
            TestBed.inject(OverlayContainer)
                .getContainerElement()
                .querySelectorAll<HTMLButtonElement>('[data-test="select-option"]')
        ).find((candidate) => candidate.textContent?.trim() === name);
        expect(option, `option "${name}"`).toBeDefined();
        option!.click();
        fixture.detectChanges();
    }

    it.each([
        ['the defaults arrive before the embedding configs', ['defaults', 'configs']],
        ['the embedding configs arrive before the defaults', ['configs', 'defaults']],
    ])('shows the default embedder when %s', (_order, responses) => {
        openStep();
        const configs = embeddingConfigsRequest();
        const defaults = defaultsRequest();
        for (const response of responses) {
            if (response === 'defaults') defaults.flush(defaultsWithEmbedder(6));
            else configs.flush(page(EMBEDDING_CONFIGS));
            fixture.detectChanges();
        }

        expect(embedderText()).toBe('Large embedder');
    });

    it('keeps the embedder the user picked before the defaults arrived', () => {
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
        fixture.detectChanges();
        pickEmbedder('Small embedder');

        defaultsRequest().flush(defaultsWithEmbedder(6));

        expect(embedderText()).toBe('Small embedder');
    });

    it('shows the default the server answers now, not an older one the app still holds', () => {
        // The defaults page of this session stored "Small embedder" as the default; it has changed since.
        TestBed.inject(DefaultModelsStorageService).updateModelsInStorage(defaultsWithEmbedder(5));
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));
        fixture.detectChanges();

        defaultsRequest().flush(defaultsWithEmbedder(6));

        expect(embedderText()).toBe('Large embedder');
    });

    it.each<[string, (request: TestRequest) => void]>([
        ['there is no default embedder', (request) => request.flush(defaultsWithEmbedder(null))],
        ['the default embedder is no longer in the list', (request) => request.flush(defaultsWithEmbedder(99))],
        [
            'loading the defaults fails',
            (request) => request.flush({ detail: 'boom' }, { status: 500, statusText: 'Server Error' }),
        ],
    ])('leaves the embedder empty when %s', (_case, answerDefaults) => {
        openStep();
        embeddingConfigsRequest().flush(page(EMBEDDING_CONFIGS));

        answerDefaults(defaultsRequest());

        expect(embedderText()).toBe(EMPTY_EMBEDDER);
    });
});
