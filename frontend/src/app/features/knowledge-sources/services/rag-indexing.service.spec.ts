import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { IndexingEstimate, StartIndexingDtoRequest } from '../models/base-rag.model';
import { RagIndexingService } from './rag-indexing.service';

const REQUEST: StartIndexingDtoRequest = { rag_id: 1, rag_type: 'naive', document_config_ids: [1] };
const ESTIMATE_URL = 'http://api/process-rag-indexing/estimate/';

describe('RagIndexingService estimate', () => {
    let service: RagIndexingService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: 'http://api/' } },
            ],
        });
        service = TestBed.inject(RagIndexingService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        http.verify();
        vi.useRealTimers();
    });

    it('resolves to null on an http error', () => {
        let result: IndexingEstimate | null | undefined;
        service.estimateIndexingOrNull(REQUEST).subscribe((value) => (result = value));
        http.expectOne(ESTIMATE_URL).flush('boom', { status: 500, statusText: 'Server Error' });
        expect(result).toBeNull();
    });

    it('resolves to null when the request exceeds the timeout', () => {
        vi.useFakeTimers();
        let result: IndexingEstimate | null | undefined;
        service.estimateIndexingOrNull(REQUEST).subscribe((value) => (result = value));
        http.expectOne(ESTIMATE_URL);
        vi.advanceTimersByTime(30001);
        expect(result).toBeNull();
    });

    it('sends document_configs only when given', () => {
        service.estimateIndexing(REQUEST, [{ document_config_id: 1, chunk_size: 500 }]).subscribe();
        const withConfigs = http.expectOne(ESTIMATE_URL).request.body;
        expect(withConfigs).toEqual({ ...REQUEST, document_configs: [{ document_config_id: 1, chunk_size: 500 }] });

        service.estimateIndexing(REQUEST, []).subscribe();
        expect(http.expectOne(ESTIMATE_URL).request.body).toEqual(REQUEST);

        service.estimateIndexing(REQUEST).subscribe();
        expect(http.expectOne(ESTIMATE_URL).request.body).toEqual(REQUEST);
    });
});
