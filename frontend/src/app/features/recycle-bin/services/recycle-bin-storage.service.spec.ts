import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { GetRecycleBinEntryResponse } from '../models/recycle-bin.model';
import { RecycleBinStorageService } from './recycle-bin-storage.service';

const API_URL = 'http://api/';

function entry(id: number): GetRecycleBinEntryResponse {
    return {
        id,
        name: `Item ${id}`,
        deleted_at: '2026-10-01T10:00:00Z',
        days_left: 5,
        details: [],
        contents: [],
        hidden_contents: [],
        contents_total: 0,
        contents_counts: [],
        owner_in_bin: false,
        owner_id: null,
    };
}

function page<Entry>(results: Entry[], count = results.length) {
    return { count, next: null, previous: null, results };
}

describe('RecycleBinStorageService', () => {
    let service: RecycleBinStorageService;
    let httpTesting: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } },
                RecycleBinStorageService,
            ],
        });
        service = TestBed.inject(RecycleBinStorageService);
        httpTesting = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpTesting.verify());

    it('sends the item type only to the Files bin and the count filter only to resource bins', () => {
        service
            .load('flow', {
                page: 1,
                query: { search: 'rep', ordering: 'days_left', contents: 'none', itemType: 'file' },
            })
            .subscribe();
        httpTesting
            .expectOne(`${API_URL}graphs/recycle-bin/?limit=50&offset=0&ordering=days_left&search=rep&contents=none`)
            .flush(page([]));

        service
            .load('storage', {
                page: 1,
                query: { search: 'rep', ordering: 'deleted_at', contents: null, itemType: 'file' },
            })
            .subscribe();
        httpTesting
            .expectOne(`${API_URL}storage/recycle-bin/?limit=50&offset=0&ordering=deleted_at&search=rep&item_type=file`)
            .flush(page([]));
    });

    it('steps back to the last page when a reload finds the shown page emptied', () => {
        service.load('secret', { page: 3 }).subscribe();
        httpTesting
            .expectOne(`${API_URL}secrets/recycle-bin/?limit=50&offset=100&ordering=-deleted_at`)
            .flush(page([], 100));
        httpTesting
            .expectOne(`${API_URL}secrets/recycle-bin/?limit=50&offset=50&ordering=-deleted_at`)
            .flush(page([entry(1)], 100));

        expect(service.page()).toEqual({ current: 2, size: 50, totalCount: 100 });
    });

    it('pages a resource bin, with keys that keep equal ids of different bins apart', () => {
        service.load('mcp_tool', { page: 2 }).subscribe();
        httpTesting
            .expectOne(`${API_URL}mcp-tools/recycle-bin/?limit=50&offset=50&ordering=-deleted_at`)
            .flush(page([entry(5)], 51));

        expect(service.items().map((item) => item.key)).toEqual(['mcp_tool-5']);
        expect(service.page()).toEqual({ current: 2, size: 50, totalCount: 51 });
    });
});
