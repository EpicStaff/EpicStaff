import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetOrganizationResponse, OrganizationDeleteReport } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { AdminOrganizationsService } from './organizations.service';

const REPORT: OrganizationDeleteReport = { organization_id: 7, affected_resources: {} };

describe('AdminOrganizationsService.deleteOrganization', () => {
    let service: AdminOrganizationsService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminOrganizationsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('sends a dry run without a body', () => {
        service.deleteOrganization(7, true).subscribe();

        const request = httpMock.expectOne('/api/admin/organizations/7/?dry_run=true');
        expect(request.request.method).toBe('DELETE');
        expect(request.request.body).toBeNull();
        request.flush(REPORT);
    });

    it('sends the verification phrase in the body of the real delete', () => {
        service.deleteOrganization(7, false, 'delete-Acme').subscribe();

        const request = httpMock.expectOne('/api/admin/organizations/7/?dry_run=false');
        expect(request.request.method).toBe('DELETE');
        expect(request.request.body).toEqual({ verification_phrase: 'delete-Acme' });
        request.flush(REPORT);
    });
});

describe('AdminOrganizationsService.listAll', () => {
    const LIST_URL = '/api/admin/organizations/';
    let service: AdminOrganizationsService;
    let httpMock: HttpTestingController;

    function organization(id: number): GetOrganizationResponse {
        return {
            id,
            name: `Org ${id}`,
            is_active: true,
            member_count: 1,
            admins: [],
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
        };
    }

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminOrganizationsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('asks for the largest pages and follows them until the last one', async () => {
        const all = firstValueFrom(service.listAll());

        httpMock.expectOne(`${LIST_URL}?page=1&page_size=200`).flush({
            count: 3,
            next: `${LIST_URL}?page=2&page_size=200`,
            previous: null,
            results: [organization(1), organization(2)],
        });
        httpMock.expectOne(`${LIST_URL}?page=2&page_size=200`).flush({
            count: 3,
            next: null,
            previous: `${LIST_URL}?page=1&page_size=200`,
            results: [organization(3)],
        });

        expect((await all).map((listed) => listed.id)).toEqual([1, 2, 3]);
    });

    it('fails when a page fails', async () => {
        const all = firstValueFrom(service.listAll());

        httpMock.expectOne(`${LIST_URL}?page=1&page_size=200`).flush({
            count: 3,
            next: `${LIST_URL}?page=2&page_size=200`,
            previous: null,
            results: [organization(1)],
        });
        httpMock
            .expectOne(`${LIST_URL}?page=2&page_size=200`)
            .flush('Server error', { status: 500, statusText: 'Internal Server Error' });

        await expect(all).rejects.toMatchObject({ status: 500 });
    });
});
