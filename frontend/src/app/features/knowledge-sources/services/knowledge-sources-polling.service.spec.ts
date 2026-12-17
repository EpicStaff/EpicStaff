import { TestBed } from '@angular/core/testing';

import { ToastService } from '../../../services/notifications';
import { NaiveRagChunkStrategy } from '../enums/naive-rag-chunk-strategy';
import { NaiveRagDocumentConfig, NaiveRagDocumentStatus } from '../models/naive-rag-document.model';
import { CollectionsApiService } from './collections-api.service';
import { CollectionsStorageService } from './collections-storage.service';
import { KnowledgeSourcesPollingService } from './knowledge-sources-polling.service';

const ADDITIONAL_PARAMS: NaiveRagDocumentConfig['additional_params'] = {
    markdown: {},
    character: {},
    csv: {},
    html: {},
    token: {},
    json: {},
};

function config(
    id: number,
    status: NaiveRagDocumentStatus,
    processedAt: string | null,
    errorMessage: string | null = null
): NaiveRagDocumentConfig {
    return {
        naive_rag_document_id: id,
        document_id: id,
        file_name: `file-${id}.txt`,
        chunk_strategy: NaiveRagChunkStrategy.TOKEN,
        chunk_size: 1000,
        chunk_overlap: 100,
        additional_params: ADDITIONAL_PARAMS,
        status,
        outdated_reasons: null,
        error_message: errorMessage,
        total_chunks: 1,
        total_embeddings: 1,
        created_at: '',
        processed_at: processedAt,
    };
}

interface ToastSpy {
    success: ReturnType<typeof vi.fn>;
    error: ReturnType<typeof vi.fn>;
}

function setup(): {
    polling: KnowledgeSourcesPollingService;
    collectionsStorage: CollectionsStorageService;
    toast: ToastSpy;
} {
    const toast: ToastSpy = { success: vi.fn(), error: vi.fn() };
    TestBed.configureTestingModule({
        providers: [
            { provide: CollectionsApiService, useValue: {} },
            { provide: ToastService, useValue: toast },
        ],
    });
    return {
        polling: TestBed.inject(KnowledgeSourcesPollingService),
        collectionsStorage: TestBed.inject(CollectionsStorageService),
        toast,
    };
}

function notify(polling: KnowledgeSourcesPollingService, configs: NaiveRagDocumentConfig[]): void {
    (
        polling as unknown as {
            notifyCompletedIndexing: (configs: NaiveRagDocumentConfig[]) => void;
        }
    ).notifyCompletedIndexing(configs);
}

describe('KnowledgeSourcesPollingService.notifyCompletedIndexing', () => {
    it('toasts success when processed_at changes from the tracked tuple (a fresh successful run)', () => {
        const { polling, collectionsStorage, toast } = setup();
        collectionsStorage.markConfigsAsProcessing([1]);

        // First tick: config is still processing — tuple (null, processing) is tracked.
        notify(polling, [config(1, 'processing', null)]);
        // Second tick: processing cleared, but it finished with a brand-new `processed_at`.
        collectionsStorage['processingConfigIdsSignal'].set(new Set());
        notify(polling, [config(1, 'completed', '2026-03-13T09:00:00Z')]);

        expect(toast.success).toHaveBeenCalledWith('Indexed: file-1.txt');
        expect(toast.error).not.toHaveBeenCalled();
    });

    it('toasts error when the status flips to failed even if processed_at is unchanged (earlier index kept)', () => {
        const { polling, collectionsStorage, toast } = setup();
        // A completed RAG that had an earlier successful index — same `processed_at`
        // will survive an incoming failure.
        const earlierIndex = '2026-02-01T12:00:00Z';
        collectionsStorage.markConfigsAsProcessing([1]);
        notify(polling, [config(1, 'processing', earlierIndex)]);

        collectionsStorage['processingConfigIdsSignal'].set(new Set());
        notify(polling, [config(1, 'failed', earlierIndex, 'oom')]);

        expect(toast.error).toHaveBeenCalledWith('Indexing file-1.txt failed: oom');
        expect(toast.success).not.toHaveBeenCalled();
    });

    it('stays silent when neither processed_at nor status changed from the tracked tuple (cancellation)', () => {
        const { polling, collectionsStorage, toast } = setup();
        const earlierIndex = '2026-02-01T12:00:00Z';
        // User cancels before the run moves the config — the tick after cancellation returns the
        // tuple unchanged from what was tracked at start.
        collectionsStorage.markConfigsAsProcessing([1]);
        notify(polling, [config(1, 'processing', earlierIndex)]);

        collectionsStorage['processingConfigIdsSignal'].set(new Set());
        notify(polling, [config(1, 'processing', earlierIndex)]);

        expect(toast.success).not.toHaveBeenCalled();
        expect(toast.error).not.toHaveBeenCalled();
    });
});
