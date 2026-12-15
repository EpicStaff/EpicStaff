import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { GetOrganizationResponse } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { OrganizationsStorageService } from './organizations-storage.service';

describe('OrganizationsStorageService', () => {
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
        return organizations.map((listed) => listed.name);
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

    /**
     * Answers list requests like the backend with a page size capped at two, whatever page size is asked for:
     * each page names the next one until the last.
     */
    function answerInPagesOfTwo(organizations: GetOrganizationResponse[]): void {
        const pageCount = Math.ceil(organizations.length / 2);
        let pending = http.match((request) => request.url === LIST_URL);
        while (pending.length) {
            for (const request of pending) {
                const page = Number(request.request.params.get('page') ?? '1');
                request.flush({
                    count: organizations.length,
                    next: page < pageCount ? `${LIST_URL}?page=${page + 1}` : null,
                    previous: page > 1 ? `${LIST_URL}?page=${page - 1}` : null,
                    results: organizations.slice((page - 1) * 2, page * 2),
                });
            }
            pending = http.match((request) => request.url === LIST_URL);
        }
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

    it('never lets a search result stand in for the unfiltered list, nor replace it once cached', async () => {
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);
        const all = await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const cached = await firstValueFrom(storage.getOrganizations());

        expect(names(all)).toEqual(['Alpha', 'Beta']);
        expect(names(cached)).toEqual(['Alpha', 'Beta']);
        expect(names(storage.listedOrganizations())).toEqual(['Alpha']);
    });

    it('loads every page of organizations into the unfiltered list', async () => {
        const loaded = firstValueFrom(storage.getOrganizations());
        answerInPagesOfTwo([ALPHA, BETA, organization(3, 'Gamma')]);

        expect(names(await loaded)).toEqual(['Alpha', 'Beta', 'Gamma']);
        expect(names(storage.organizations())).toEqual(['Alpha', 'Beta', 'Gamma']);
    });

    it('shows a deactivation in both lists', async () => {
        await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const deactivated = firstValueFrom(storage.deactivateOrganization(ALPHA.id));
        http.expectOne(`${LIST_URL}${ALPHA.id}/deactivate/`).flush(null);
        await deactivated;

        const activity = (organizations: GetOrganizationResponse[]): [string, boolean][] =>
            organizations.map((listed) => [listed.name, listed.is_active]);
        expect(activity(storage.organizations())).toEqual([
            ['Alpha', false],
            ['Beta', true],
        ]);
        expect(activity(storage.listedOrganizations())).toEqual([['Alpha', false]]);
    });

    it.each([
        { dryRun: true, remaining: ['Alpha', 'Beta'], listed: ['Alpha'] },
        { dryRun: false, remaining: ['Beta'], listed: [] },
    ])('after a delete with dry run $dryRun both lists hold $remaining', async ({ dryRun, remaining, listed }) => {
        await answered(firstValueFrom(storage.getOrganizations()), [ALPHA, BETA]);
        await answered(firstValueFrom(storage.listOrganizations({ search: 'al' })), [ALPHA]);

        const deleted = firstValueFrom(storage.deleteOrganization(ALPHA.id, dryRun));
        http.expectOne((request) => request.url === `${LIST_URL}${ALPHA.id}/`).flush({
            organization_id: ALPHA.id,
            affected_resources: {},
        });
        await deleted;

        expect(names(storage.organizations())).toEqual(remaining);
        expect(names(storage.listedOrganizations())).toEqual(listed);
    });
});
