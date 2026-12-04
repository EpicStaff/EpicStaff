import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { BulkDeleteResponse } from '@shared/models';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { ConfigService } from '../../../services/config';
import { LLMConfigService } from './llm-config.service';

function buildResponse(overrides: Partial<BulkDeleteResponse> = {}): BulkDeleteResponse {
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

describe('LLMConfigService', () => {
    let service: LLMConfigService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as ConfigService },
            ],
        });
        service = TestBed.inject(LLMConfigService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it.each([
        { name: 'a dry run', options: { dryRun: true }, dryRun: 'true' },
        { name: 'a real delete', options: {}, dryRun: null },
    ])('posts { ids } to the bulk-delete endpoint for $name', ({ options, dryRun }) => {
        service.bulkDelete([1, 2], options).subscribe();

        const req = httpMock.expectOne((request) => request.url === '/api/llm-configs/bulk-delete/');
        expect(req.request.method).toBe('POST');
        expect(req.request.params.get('dry_run')).toBe(dryRun);
        expect(req.request.body).toEqual({ ids: [1, 2] });
        req.flush(buildResponse());
    });
});
