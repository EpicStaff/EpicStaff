import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { BulkDeleteResponse, SystemOneConfig } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { SystemOneConfigStorageService } from './system-one-config-storage.service';

const NO_REVIEW = { connection: {}, needs_review: false, review_reasons: [], model_allowed: true };
const NO_AUTHORSHIP = {
    created_by: null,
    created_at: '2026-10-01T10:00:00Z',
    last_edited_by: null,
    last_edited_at: null,
};

function config(id: number, name: string): SystemOneConfig {
    return {
        id,
        custom_name: name,
        provider: 'typesafe',
        model_name: 'jev-1.14.0',
        api_key_secret_id: 5,
        llm_config: null,
        ...NO_REVIEW,
        ...NO_AUTHORSHIP,
    };
}

function bulkResponse(overrides: Partial<BulkDeleteResponse>): BulkDeleteResponse {
    return {
        dry_run: false,
        deleted_count: 0,
        deleted_ids: [],
        deletable_ids: [],
        not_found_ids: [],
        skipped: [],
        usage: {},
        ...overrides,
    };
}

describe('SystemOneConfigStorageService', () => {
    let storage: SystemOneConfigStorageService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        storage = TestBed.inject(SystemOneConfigStorageService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    function load(configs: SystemOneConfig[]): void {
        storage.getAllConfigs().subscribe();
        http.expectOne((request) => request.url === '/api/system-one-configs/').flush({ results: configs });
    }

    it('sends each write and keeps the cached list in step with the result', () => {
        load([config(1, 'a'), config(2, 'b'), config(3, 'c')]);

        storage
            .createConfig({
                custom_name: 'd',
                provider: 'typesafe',
                model_name: 'jev-1.14.0',
                api_key_secret_id: 5,
                llm_config: null,
            })
            .subscribe();
        http.expectOne({ method: 'POST', url: '/api/system-one-configs/' }).flush(config(4, 'd'));

        storage.updateConfig(3, { custom_name: 'renamed' }).subscribe();
        const update = http.expectOne({ method: 'PATCH', url: '/api/system-one-configs/3/' });
        expect(update.request.body).toEqual({ custom_name: 'renamed' });
        update.flush(config(3, 'renamed'));

        storage.bulkDelete([1, 2]).subscribe();
        const deletion = http.expectOne((request) => request.url === '/api/system-one-configs/bulk-delete/');
        expect(deletion.request.method).toBe('POST');
        expect(deletion.request.params.get('dry_run')).toBeNull();
        expect(deletion.request.body).toEqual({ ids: [1, 2] });
        deletion.flush(bulkResponse({ deleted_count: 1, deleted_ids: [1], not_found_ids: [2] }));

        expect(storage.configs().map((item) => [item.id, item.custom_name])).toEqual([
            [4, 'd'],
            [3, 'renamed'],
        ]);
    });

    it('asks for a dry run when previewing a bulk delete, and keeps the cache', () => {
        load([config(1, 'a')]);

        storage.previewBulkDelete([1]).subscribe();
        const request = http.expectOne((req) => req.url === '/api/system-one-configs/bulk-delete/');
        request.flush(bulkResponse({ dry_run: true, deletable_ids: [1] }));

        expect(request.request.params.get('dry_run')).toBe('true');
        expect(storage.configs()).toHaveLength(1);
    });

    it('serves a second load from the cache and refetches when forced', () => {
        load([config(1, 'a')]);

        storage.getAllConfigs().subscribe();
        http.expectNone('/api/system-one-configs/');

        storage.getAllConfigs(true).subscribe();
        http.expectOne((request) => request.url === '/api/system-one-configs/').flush({
            results: [config(1, 'a'), config(2, 'b')],
        });

        expect(storage.configs().map((item) => item.id)).toEqual([1, 2]);
    });

    it('empties the cache on clear and loads again afterwards', () => {
        load([config(1, 'a')]);

        storage.clear();
        expect(storage.configs()).toEqual([]);

        storage.getAllConfigs().subscribe();
        http.expectOne((request) => request.url === '/api/system-one-configs/').flush({ results: [] });
    });
});
