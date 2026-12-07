import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { AuditPresetsApiService } from './audit-presets-api.service';

describe('AuditPresetsApiService', () => {
    let service: AuditPresetsApiService;
    let http: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
            ],
        });
        service = TestBed.inject(AuditPresetsApiService);
        http = TestBed.inject(HttpTestingController);
    });

    it('lists and deletes presets scoped to the domain', () => {
        let presets: unknown;
        service.getPresets('user_actions').subscribe((value) => (presets = value));

        const list = http.expectOne((req) => req.url === '/api/audit-filter-presets/');
        expect(list.request.params.get('domain')).toBe('user_actions');
        expect(list.request.params.get('limit')).toBe('1000');
        list.flush({ count: 1, next: null, previous: null, results: [{ id: 3, name: 'Failed runs' }] });
        expect(presets).toEqual([{ id: 3, name: 'Failed runs' }]);

        service.deletePreset('sessions', 7).subscribe();
        const deletion = http.expectOne((req) => req.url === '/api/audit-filter-presets/7/');
        expect(deletion.request.method).toBe('DELETE');
        expect(deletion.request.params.get('domain')).toBe('sessions');
    });
});
