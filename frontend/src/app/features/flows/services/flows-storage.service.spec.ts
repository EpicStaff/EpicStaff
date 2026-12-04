import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { BulkDeleteResponse } from '@shared/models';

import { ConfigService } from '../../../services/config';
import { GetGraphLightRequest } from '../models/graph.model';
import { FlowsStorageService } from './flows-storage.service';
import { LabelsStorageService } from './labels-storage.service';

function bulkDeleteResponse(overrides: Partial<BulkDeleteResponse> = {}): BulkDeleteResponse {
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

function flow(id: number, overrides: Partial<GetGraphLightRequest> = {}): GetGraphLightRequest {
    return { id, uuid: `uuid-${id}`, name: `Flow ${id}`, description: '', ...overrides };
}

describe('FlowsStorageService bulk delete', () => {
    let service: FlowsStorageService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: LabelsStorageService, useValue: { labels: () => [] } as unknown as LabelsStorageService },
            ],
        });
        service = TestBed.inject(FlowsStorageService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    function loadFlows(flows: GetGraphLightRequest[]): void {
        service.getFlows(true).subscribe();
        http.expectOne('/api/graph-light/').flush({ count: flows.length, next: null, previous: null, results: flows });
    }

    function expectBulkDelete(): TestRequest {
        return http.expectOne((request) => request.method === 'POST' && request.url === '/api/graphs/bulk-delete/');
    }

    it('previews a delete as a dry run, then drops deleted and already-missing flows from the list, parent subflows, the selection and the include filter', () => {
        loadFlows([flow(1), flow(2, { subflows: [{ id: 1, name: 'Flow 1', description: '' }] }), flow(3)]);
        service.selectedFlowIds.set([1, 3]);
        service.patchFilter({ includedFlowIds: [1, 2, 3] });

        service.previewBulkDelete([1, 3]).subscribe();
        const preview = expectBulkDelete();
        expect(preview.request.params.get('dry_run')).toBe('true');
        preview.flush(bulkDeleteResponse({ dry_run: true, deletable_ids: [1, 3] }));
        expect(service.flows().map((f) => f.id)).toEqual([3, 2, 1]);

        service.bulkDelete([1, 3]).subscribe();
        const request = expectBulkDelete();
        expect(request.request.body).toEqual({ ids: [1, 3] });
        expect(request.request.params.has('dry_run')).toBe(false);
        request.flush(bulkDeleteResponse({ deleted_ids: [1], not_found_ids: [3] }));

        expect(service.flows().map((f) => f.id)).toEqual([2]);
        expect(service.flows()[0].subflows).toEqual([]);
        expect(service.selectedFlowIds()).toEqual([]);
        expect(service.getCurrentFilter().includedFlowIds).toEqual([2]);
    });

    it('clears the include filter once every flow in it is deleted', () => {
        loadFlows([flow(1), flow(2), flow(3)]);
        service.patchFilter({ includedFlowIds: [1, 3] });

        service.bulkDelete([1, 3]).subscribe();
        expectBulkDelete().flush(bulkDeleteResponse({ deleted_ids: [1, 3] }));

        expect(service.getCurrentFilter().includedFlowIds).toBeNull();
    });
});
