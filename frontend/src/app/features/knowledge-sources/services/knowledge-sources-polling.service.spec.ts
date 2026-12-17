import { TestBed } from '@angular/core/testing';
import { of } from 'rxjs';

import { ToastService } from '../../../services/notifications';
import { RagStatus } from '../models/base-rag.model';
import { CreateCollectionDtoResponse } from '../models/collection.model';
import { GraphRagDocument, GraphRagDocumentStatus } from '../models/graph-rag-document.model';
import { CollectionsApiService } from './collections-api.service';
import { DocumentsStorageService } from './documents-storage.service';
import { GraphRagService } from './graph-rag.service';
import { KnowledgeSourcesPollingService } from './knowledge-sources-polling.service';

const COLLECTION_ID = 1;
const RAG_ID = 7;
const DOCUMENT_ID = 10;
const FILE_NAME = 'report.pdf';
const POLL_INTERVAL_MS = 5_000;

function collectionDetails(ragStatus: RagStatus, processingIds: number[]): CreateCollectionDtoResponse {
    return {
        collection_id: COLLECTION_ID,
        collection_name: 'c',
        description: null,
        status: 'completed',
        document_count: 1,
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
        rag_configurations: [
            {
                rag_id: RAG_ID,
                rag_type: 'graph',
                status: ragStatus,
                processing_document_ids: processingIds,
                indexing_usage: {},
                indexed_at: null,
            },
        ],
    } as unknown as CreateCollectionDtoResponse;
}

function graphDocuments(status: GraphRagDocumentStatus): { documents: GraphRagDocument[] } {
    return {
        documents: [
            {
                graph_rag_document_id: DOCUMENT_ID,
                document_id: 99,
                file_name: FILE_NAME,
                file_size: 1,
                status,
                created_at: '2026-01-01T00:00:00Z',
            },
        ],
    };
}

type Outcome = 'success' | 'error' | 'none';

// RAG status and the document's own status, both as seen by the poll that no longer lists the
// document as processing. A restart or an outside cancel leaves the document on its earlier status.
const CASES: { ragStatus: RagStatus; documentStatus: GraphRagDocumentStatus; outcome: Outcome }[] = [
    { ragStatus: 'completed', documentStatus: 'completed', outcome: 'success' },
    { ragStatus: 'completed', documentStatus: 'new', outcome: 'success' },
    { ragStatus: 'completed', documentStatus: 'failed', outcome: 'error' },
    { ragStatus: 'failed', documentStatus: 'new', outcome: 'error' },
    { ragStatus: 'failed', documentStatus: 'completed', outcome: 'error' },
    { ragStatus: 'failed', documentStatus: 'failed', outcome: 'error' },
    { ragStatus: 'cancelled', documentStatus: 'new', outcome: 'none' },
    { ragStatus: 'cancelled', documentStatus: 'completed', outcome: 'none' },
    { ragStatus: 'outdated', documentStatus: 'completed', outcome: 'success' },
    { ragStatus: 'outdated', documentStatus: 'new', outcome: 'none' },
];

describe('KnowledgeSourcesPollingService graph rag indexing toasts', () => {
    let service: KnowledgeSourcesPollingService;
    let toast: { success: ReturnType<typeof vi.fn>; error: ReturnType<typeof vi.fn> };
    let collectionResponses: CreateCollectionDtoResponse[];
    let documentResponses: { documents: GraphRagDocument[] }[];

    beforeEach(() => {
        vi.useFakeTimers();
        vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
        toast = { success: vi.fn(), error: vi.fn() };
        collectionResponses = [];
        documentResponses = [];

        TestBed.configureTestingModule({
            providers: [
                { provide: ToastService, useValue: toast },
                {
                    provide: CollectionsApiService,
                    useValue: {
                        getCollections: () => of([]),
                        getCollectionById: () => of(collectionResponses.shift()),
                    },
                },
                { provide: DocumentsStorageService, useValue: { refreshDocumentsByCollectionId: () => of([]) } },
                { provide: GraphRagService, useValue: { getRagDocuments: () => of(documentResponses.shift()) } },
            ],
        });
        service = TestBed.inject(KnowledgeSourcesPollingService);
    });

    afterEach(() => {
        service.stopPagePolling();
        service.stopGraphRagDocumentsPolling();
        vi.useRealTimers();
        vi.restoreAllMocks();
    });

    it.each(CASES)(
        'rag $ragStatus, document $documentStatus -> $outcome toast after the document leaves processing',
        ({ ragStatus, documentStatus, outcome }) => {
            // First poll: the document is being indexed. Second poll: it is no longer processing.
            collectionResponses.push(collectionDetails('processing', [DOCUMENT_ID]), collectionDetails(ragStatus, []));
            documentResponses.push(graphDocuments('new'), graphDocuments(documentStatus));

            service.startGraphRagDocumentsPolling(RAG_ID, COLLECTION_ID);
            service.startPagePolling();

            vi.advanceTimersByTime(POLL_INTERVAL_MS);
            expect(toast.success).not.toHaveBeenCalled();
            expect(toast.error).not.toHaveBeenCalled();

            vi.advanceTimersByTime(POLL_INTERVAL_MS);

            if (outcome === 'success') {
                expect(toast.success).toHaveBeenCalledTimes(1);
                expect(toast.success.mock.calls[0][0]).toContain(FILE_NAME);
                expect(toast.error).not.toHaveBeenCalled();
            } else if (outcome === 'error') {
                expect(toast.error).toHaveBeenCalledTimes(1);
                expect(toast.error.mock.calls[0][0]).toContain(FILE_NAME);
                expect(toast.success).not.toHaveBeenCalled();
            } else {
                expect(toast.success).not.toHaveBeenCalled();
                expect(toast.error).not.toHaveBeenCalled();
            }
        }
    );
});
