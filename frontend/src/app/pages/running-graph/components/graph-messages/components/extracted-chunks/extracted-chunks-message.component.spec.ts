import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ExtractedChunksMessageData, GraphMessage, MessageType } from '../../../../models/graph-session-message.model';
import { ExtractedChunksMessageComponent } from './extracted-chunks-message.component';

const BASE_DATA: ExtractedChunksMessageData = {
    agent_id: 1,
    collection_id: 1,
    retrieved_chunks: 0,
    knowledge_query: 'what is epicstaff',
    chunks: [],
    message_type: MessageType.EXTRACTED_CHUNKS,
    rag_search_config: {},
};

function render(overrides: Partial<ExtractedChunksMessageData>): HTMLElement {
    TestBed.configureTestingModule({
        imports: [ExtractedChunksMessageComponent],
        providers: [provideHttpClient(), provideHttpClientTesting()],
    });
    const fixture = TestBed.createComponent(ExtractedChunksMessageComponent);
    const message: GraphMessage = {
        id: 1,
        session: 1,
        name: 'knowledge',
        execution_order: 1,
        created_at: '2026-10-01T00:00:00Z',
        message_data: { ...BASE_DATA, ...overrides },
        metadata: {},
    };
    fixture.componentRef.setInput('message', message);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
}

function texts(element: HTMLElement, selector: string): string[] {
    return Array.from(element.querySelectorAll(selector)).map((node) => node.textContent?.trim() ?? '');
}

describe('ExtractedChunksMessageComponent', () => {
    // jsdom has no ResizeObserver; the chunk source's overflow tooltip needs one.
    beforeEach(() =>
        vi.stubGlobal(
            'ResizeObserver',
            class {
                observe(): void {}
                unobserve(): void {}
                disconnect(): void {}
            }
        )
    );
    afterEach(() => vi.unstubAllGlobals());

    it('renders an old crew-path graph message (string chunk, rag_strategy only) as the answer', () => {
        const element = render({
            retrieved_chunks: 1,
            chunks: ['Old answer'],
            rag_search_config: { rag_strategy: 'graph', method: 'global', max_context_tokens: 2000 },
        });

        expect(texts(element, '.stat .value')).toEqual(['Global', '2000']);
        expect(texts(element, '.chunk-order')).toEqual(['Answer']);
        expect(texts(element, '.meta .status-badge__label')).toEqual(['Graph RAG']);
        expect(texts(element, '.chunk-text')).toEqual(['Old answer']);
    });
});
