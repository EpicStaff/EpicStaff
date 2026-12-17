import { TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { IndexingUsage } from '../../models/base-rag.model';
import { CollectionStatus, CreateCollectionDtoResponse } from '../../models/collection.model';
import { CollectionDetailsGraphRag } from '../../models/graph-rag.model';
import { CollectionsApiService } from '../../services/collections-api.service';
import { CollectionsStorageService } from '../../services/collections-storage.service';
import { GraphRagTabbedViewComponent } from './graph-rag-tabbed-view.component';

const RAG_ID = 5;

const GRAPH_RAG: CollectionDetailsGraphRag = {
    embedder_id: '2',
    embedder_name: 'Large embedder',
    llm_name: 'GPT config',
    is_ready_for_indexing: true,
    message: null,
    rag_id: RAG_ID,
    rag_type: 'graph',
    require_reindexing: false,
    reindex_reason: {},
    status: 'completed',
    processing_document_ids: [],
    indexing_usage: {},
    processed_at: null,
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
};

const COLLECTION: CreateCollectionDtoResponse = {
    collection_id: 7,
    collection_name: 'CoreStack',
    description: null,
    status: CollectionStatus.COMPLETED,
    document_count: 1,
    rag_configurations: [],
    created_at: '2026-03-12T13:28:23Z',
    updated_at: '2026-03-12T13:28:23Z',
    created_by: null,
    last_edited_by: null,
    last_edited_at: '2026-03-12T13:28:23Z',
};

const FAILED_RUN_USAGE: IndexingUsage = {
    last_run: {
        embedding_tokens: 120,
        llm_input_tokens: 900,
        llm_output_tokens: 0,
        cost_usd: 0.01,
        completed_at: '2026-03-12T14:00:00Z',
    },
    total: { embedding_tokens: 120, llm_input_tokens: 900, llm_output_tokens: 0, cost_usd: 0.01 },
};

function renderWithGraphRag(processedAt: string | null, indexingUsage: IndexingUsage) {
    TestBed.configureTestingModule({ providers: [{ provide: CollectionsApiService, useValue: {} }] });
    TestBed.inject(CollectionsStorageService).updateOrCreateCollectionInCache({
        ...COLLECTION,
        rag_configurations: [{ ...GRAPH_RAG, processed_at: processedAt, indexing_usage: indexingUsage }],
    });
    const fixture = TestBed.createComponent(GraphRagTabbedViewComponent);
    fixture.componentRef.setInput('ragId', RAG_ID);
    fixture.detectChanges();
    return fixture;
}

describe('GraphRagTabbedViewComponent', () => {
    it.each<[string, string | null, IndexingUsage, boolean]>([
        ['an imported RAG: indexed, no usage recorded', '2026-03-12T14:00:00Z', {}, true],
        ['a RAG never indexed', null, {}, false],
        ['a RAG whose run failed before producing a graph', null, FAILED_RUN_USAGE, false],
    ])('opens the graph tabs only for an indexed RAG: %s', (_case, processedAt, indexingUsage, tabsEnabled) => {
        const fixture = renderWithGraphRag(processedAt, indexingUsage);

        for (const tab of ['graph-rag-tab-visualization', 'graph-rag-tab-data-tables']) {
            const tabElement = fixture.debugElement.query(By.css(`[data-test="${tab}"]`));
            const button: HTMLButtonElement = tabElement.nativeElement.querySelector('button');
            expect({ tab, disabled: button.disabled }).toEqual({ tab, disabled: !tabsEnabled });
            expect({ tab, tooltipShown: !tabElement.injector.get(MatTooltip).disabled }).toEqual({
                tab,
                tooltipShown: !tabsEnabled,
            });
        }
    });
});
