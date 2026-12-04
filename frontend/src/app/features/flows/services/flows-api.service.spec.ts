import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';

import { ConfigService } from '../../../services/config';
import { FlowsApiService } from './flows-api.service';

describe('FlowsApiService', () => {
    const graphLightUrl = '/api/graph-light/';

    let service: FlowsApiService;
    let httpMock: HttpTestingController;

    const expectFirstPage = (): TestRequest =>
        httpMock.expectOne((request) => request.url === graphLightUrl && !request.params.has('offset'));

    const expectPageAtOffset = (offset: number): TestRequest =>
        httpMock.expectOne((request) => request.params.get('offset') === offset.toString());

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(FlowsApiService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('requests the remaining pages at the relative url with the right offsets and preserved filters', () => {
        let result: { id: number }[] | undefined;
        service.getGraphsLight({ label_id: 7, no_label: true }).subscribe((flows) => (result = flows));

        expectFirstPage().flush({
            count: 120,
            next: 'http://internal-host:8000/api/graph-light/?label_id=7&limit=50&no_label=true&offset=50',
            previous: null,
            results: Array.from({ length: 50 }, (_, index) => ({ id: index + 1 })),
        });

        const secondRequest = expectPageAtOffset(50);
        const thirdRequest = expectPageAtOffset(100);
        for (const pendingRequest of [secondRequest, thirdRequest]) {
            expect(pendingRequest.request.url).toBe(graphLightUrl);
            expect(pendingRequest.request.params.get('limit')).toBe('50');
            expect(pendingRequest.request.params.get('label_id')).toBe('7');
            expect(pendingRequest.request.params.get('no_label')).toBe('true');
        }

        thirdRequest.flush({
            count: 120,
            next: null,
            previous: graphLightUrl,
            results: Array.from({ length: 20 }, (_, index) => ({ id: index + 101 })),
        });
        expect(result).toBeUndefined();
        secondRequest.flush({
            count: 120,
            next: graphLightUrl,
            previous: graphLightUrl,
            results: Array.from({ length: 50 }, (_, index) => ({ id: index + 51 })),
        });

        expect(result?.length).toBe(120);
        expect(result?.[0]).toEqual({ id: 120 });
        expect(result?.[119]).toEqual({ id: 1 });
    });

    it('keeps only the first occurrence of a flow that appears on two pages', () => {
        let result: unknown;
        service.getGraphsLight().subscribe((flows) => (result = flows));

        expectFirstPage().flush({
            count: 4,
            next: '/api/graph-light/?limit=2&offset=2',
            previous: null,
            results: [
                { id: 1, name: 'first page' },
                { id: 2, name: 'first page' },
            ],
        });
        expectPageAtOffset(2).flush({
            count: 4,
            next: null,
            previous: graphLightUrl,
            results: [
                { id: 2, name: 'second page' },
                { id: 3, name: 'second page' },
            ],
        });

        expect(result).toEqual([
            { id: 3, name: 'second page' },
            { id: 2, name: 'first page' },
            { id: 1, name: 'first page' },
        ]);
    });

    it('errors without emitting partial results when a remaining page fails', () => {
        let result: unknown;
        let error: unknown;
        service.getGraphsLight().subscribe({ next: (flows) => (result = flows), error: (caught) => (error = caught) });

        expectFirstPage().flush({
            count: 3,
            next: '/api/graph-light/?limit=1&offset=1',
            previous: null,
            results: [{ id: 1 }],
        });
        const thirdRequest = expectPageAtOffset(2);
        expectPageAtOffset(1).flush('Server error', { status: 500, statusText: 'Internal Server Error' });

        expect(result).toBeUndefined();
        expect(error).toBeDefined();
        expect(thirdRequest.cancelled).toBe(true);
    });

    it('falls back to the first page size when next has no limit', () => {
        service.getGraphsLight().subscribe();

        expectFirstPage().flush({
            count: 3,
            next: '/api/graph-light/?offset=2',
            previous: null,
            results: [{ id: 1 }, { id: 2 }],
        });

        expectPageAtOffset(2).flush({ count: 3, next: null, previous: null, results: [{ id: 3 }] });
    });

    it('sends the label filter and makes a single request when the first page has no next page', () => {
        let result: unknown;
        service.getGraphsLight({ label_id: 7, no_label: true }).subscribe((flows) => (result = flows));

        const request = expectFirstPage();
        expect(request.request.params.get('label_id')).toBe('7');
        expect(request.request.params.get('no_label')).toBe('true');
        request.flush({ count: 2, next: null, previous: null, results: [{ id: 1 }, { id: 2 }] });

        expect(result).toEqual([{ id: 2 }, { id: 1 }]);
    });

    describe('getGraphVersions', () => {
        const graphVersionsUrl = '/api/graph-versions/';

        it('sends graph_id on every page and keeps the server order across pages', () => {
            let result: unknown;
            service.getGraphVersions(2).subscribe((versions) => (result = versions));

            const firstRequest = httpMock.expectOne(
                (request) => request.url === graphVersionsUrl && !request.params.has('offset')
            );
            expect(firstRequest.request.params.keys()).toEqual(['graph_id']);
            expect(firstRequest.request.params.get('graph_id')).toBe('2');
            firstRequest.flush({
                count: 3,
                next: 'http://internal-host:8000/api/graph-versions/?graph_id=2&limit=2&offset=2',
                previous: null,
                results: [{ id: 70 }, { id: 90 }],
            });

            const secondRequest = expectPageAtOffset(2);
            expect(secondRequest.request.url).toBe(graphVersionsUrl);
            expect(secondRequest.request.params.get('graph_id')).toBe('2');
            expect(secondRequest.request.params.get('limit')).toBe('2');
            secondRequest.flush({ count: 3, next: null, previous: graphVersionsUrl, results: [{ id: 80 }] });

            expect(result).toEqual([{ id: 70 }, { id: 90 }, { id: 80 }]);
        });
    });
});
