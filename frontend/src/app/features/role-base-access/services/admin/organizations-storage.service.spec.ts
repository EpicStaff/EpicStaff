import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetOrganizationResponse, OrganizationDeleteReport } from '@shared/models';
import { firstValueFrom, of } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { AdminOrganizationsService } from './organizations.service';
import { OrganizationsStorageService } from './organizations-storage.service';

const REPORT: OrganizationDeleteReport = { organization_id: 7, affected_resources: {} };

describe('OrganizationsStorageService.deleteOrganization', () => {
    let storage: OrganizationsStorageService;
    let apiService: { deleteOrganization: ReturnType<typeof vi.fn> };

    beforeEach(() => {
        apiService = { deleteOrganization: vi.fn(() => of(REPORT)) };
        TestBed.configureTestingModule({
            providers: [
                { provide: AdminOrganizationsService, useValue: apiService as unknown as AdminOrganizationsService },
            ],
        });
        storage = TestBed.inject(OrganizationsStorageService);
    });

    it('forwards the verification phrase to the API service', async () => {
        await firstValueFrom(storage.deleteOrganization(7, false, 'delete-Acme'));

        expect(apiService.deleteOrganization).toHaveBeenCalledWith(7, false, 'delete-Acme');
    });

    it('forwards no phrase for a dry run', async () => {
        await firstValueFrom(storage.deleteOrganization(7, true));

        expect(apiService.deleteOrganization).toHaveBeenCalledWith(7, true, undefined);
    });
});

describe('OrganizationsStorageService filtered list', () => {
    const LIST_URL = '/api/admin/organizations/';
    const ALPHA = organization(1, 'Alpha');
    const BETA = organization(2, 'Beta');

    let storage: OrganizationsStorageService;
    let http: HttpTestingController;

    function organization(id: number, name: string): GetOrganizationResponse {
        return {
            id,
            name,
            is_active: true,
            member_count: 1,
            admins: [],
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
        };
    }

    function names(organizations: GetOrganizationResponse[]): string[] {
        return organizations.map((listed) => `${listed.name}${listed.is_active ? '' : ' (deactivated)'}`);
    }

    /** Subscribes to `source` and answers the one list request it sends with `organizations`. */
    async function answered(
        source: Promise<GetOrganizationResponse[]>,
        organizations: GetOrganizationResponse[]
    ): Promise<GetOrganizationResponse[]> {
        http.expectOne((request) => request.url === LIST_URL).flush({
            count: organizations.length,
            next: null,
            previous: null,
            results: organizations,
        });
        return source;
    }

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        storage = TestBed.inject(OrganizationsStorageService);
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => http.verify());

    it('does not let a search result stand in for the unfiltered list', async () => {
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const all = await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);

        expect(names(all)).toEqual(['Alpha', 'Beta']);
    });

    it('keeps the cached unfiltered list when a search runs after it', async () => {
        await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const cached = await firstValueFrom(storage.getOrganizations());

        expect(names(cached)).toEqual(['Alpha', 'Beta']);
        expect(names(storage.listedOrganizations())).toEqual(['Alpha']);
    });

    it('shows a deactivation in both lists', async () => {
        await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const deactivated = firstValueFrom(storage.deactivateOrganization(ALPHA.id));
        http.expectOne(`${LIST_URL}${ALPHA.id}/deactivate/`).flush(null);
        await deactivated;

        expect(names(storage.organizations())).toEqual(['Alpha (deactivated)', 'Beta']);
        expect(names(storage.listedOrganizations())).toEqual(['Alpha (deactivated)']);
    });
});
