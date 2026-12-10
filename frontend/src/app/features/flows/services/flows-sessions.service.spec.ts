import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { GraphSessionService, SessionRunType } from './flows-sessions.service';

describe('GraphSessionService list filters', () => {
    let service: GraphSessionService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(GraphSessionService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it.each<[SessionRunType[] | undefined, string | null]>([
        [['test'], 'true'],
        [['live'], 'false'],
        [['test', 'live'], null],
        [[], null],
        [undefined, null],
    ])('sends is_test_run for run type %j as %s on the flow and the global sessions lists', (runType, expected) => {
        service.getSessionsByGraphId(3, false, 10, 0, ['all'], null, null, null, [], null, runType).subscribe();
        const flowRequest = httpMock.expectOne((req) => req.url === '/api/sessions/');
        expect(flowRequest.request.params.get('graph_id')).toBe('3');
        expect(flowRequest.request.params.get('is_test_run')).toBe(expected);
        flowRequest.flush({ count: 0, results: [] });

        service.getGlobalSessions(10, 0, ['all'], '-created_at', [], [], false, null, null, runType).subscribe();
        const globalRequest = httpMock.expectOne((req) => req.url === '/api/sessions/');
        expect(globalRequest.request.params.get('is_test_run')).toBe(expected);
        globalRequest.flush({ count: 0, results: [] });
    });

    it('sends id_search on the flow sessions list only when a search term is given', () => {
        service.getSessionsByGraphId(3, false, 10, 0, ['all'], null, '42').subscribe();
        const searched = httpMock.expectOne((req) => req.url === '/api/sessions/');
        expect(searched.request.params.get('id_search')).toBe('42');
        searched.flush({ count: 0, results: [] });

        service.getSessionsByGraphId(3, false, 10, 0, ['all'], null, '').subscribe();
        const unsearched = httpMock.expectOne((req) => req.url === '/api/sessions/');
        expect(unsearched.request.params.has('id_search')).toBe(false);
        unsearched.flush({ count: 0, results: [] });
    });
});
