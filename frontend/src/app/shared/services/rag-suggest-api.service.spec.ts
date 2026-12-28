import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GraphSuggestRequest, NaiveSuggestRequest, SuggestResponse } from '@shared/models';

import { ConfigService } from '../../services/config';
import { RagSuggestApiService } from './rag-suggest-api.service';

const NAIVE_URL = '/api/naive-rag/suggest-search-params/';
const GRAPH_URL = '/api/graph-rag/suggest-search-params/';

const RESPONSE = { suggested_params: { search_limit: 7 } } as unknown as SuggestResponse;

describe('RagSuggestApiService', () => {
    let backend: HttpTestingController;
    let service: RagSuggestApiService;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        backend = TestBed.inject(HttpTestingController);
        service = TestBed.inject(RagSuggestApiService);
    });

    afterEach(() => backend.verify());

    it('posts the naive request body to the naive suggest endpoint', () => {
        const body: NaiveSuggestRequest = { knowledge_collection_id: 4, user_custom_params: { search_limit: 3 } };
        const received = vi.fn();

        service.suggestNaiveSearchParams(body).subscribe(received);
        const request = backend.expectOne({ method: 'POST', url: NAIVE_URL });
        request.flush(RESPONSE);

        expect(request.request.body).toEqual(body);
        expect(received).toHaveBeenCalledWith(RESPONSE);
    });

    it('posts the graph request body to the graph suggest endpoint', () => {
        const body: GraphSuggestRequest = { knowledge_collection_id: 4, llm_config_id: 9, search_method: 'basic' };
        const received = vi.fn();

        service.suggestGraphSearchParams(body).subscribe(received);
        const request = backend.expectOne({ method: 'POST', url: GRAPH_URL });
        request.flush(RESPONSE);

        expect(request.request.body).toEqual(body);
        expect(received).toHaveBeenCalledWith(RESPONSE);
    });

    it.each([
        {
            name: 'naive',
            url: NAIVE_URL,
            call: (body: object) => service.suggestNaiveSearchParams(body as NaiveSuggestRequest),
            body: { knowledge_collection_id: 4 },
            other: { knowledge_collection_id: 5 },
        },
        {
            name: 'graph',
            url: GRAPH_URL,
            call: (body: object) => service.suggestGraphSearchParams(body as GraphSuggestRequest),
            body: { knowledge_collection_id: 4, llm_config_id: 9, search_method: 'basic' },
            other: { knowledge_collection_id: 4, llm_config_id: 9, search_method: 'local' },
        },
    ])(
        'sends one $name request for concurrent identical calls and a new one once it is done',
        ({ url, call, body, other }) => {
            const first = vi.fn();
            const second = vi.fn();

            call(body).subscribe(first);
            call(body).subscribe(second);
            backend.expectOne({ method: 'POST', url }).flush(RESPONSE);

            expect(first).toHaveBeenCalledWith(RESPONSE);
            expect(second).toHaveBeenCalledWith(RESPONSE);

            call(body).subscribe();
            call(other).subscribe();
            const repeated = backend.match({ method: 'POST', url });
            expect(repeated.map((request) => request.request.body)).toEqual([body, other]);
            repeated.forEach((request) => request.flush(RESPONSE));
        }
    );
});
