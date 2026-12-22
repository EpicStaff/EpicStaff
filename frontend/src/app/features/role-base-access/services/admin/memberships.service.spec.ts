import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AdminMembershipRow } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { MembershipsService } from './memberships.service';

const LIST_URL = '/api/admin/memberships/';

function membership(id: number): AdminMembershipRow {
    return {
        id,
        user: {
            id,
            email: `user${id}@example.com`,
            display_name: null,
            avatar_url: null,
            is_superadmin: false,
            is_active: true,
            last_login: null,
        },
        role: { id: 3, name: 'Member' },
        org: { id: 1, name: 'A' },
        joined_at: '2026-01-01T00:00:00Z',
    };
}

describe('MembershipsService.listAll', () => {
    let service: MembershipsService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(MembershipsService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    function expectPage(page: number): TestRequest {
        return httpMock.expectOne((request) => request.url === LIST_URL && request.params.get('page') === String(page));
    }

    it('follows the pages until the last one and keeps the filters on each page', async () => {
        const all = firstValueFrom(service.listAll({ org_ids: [1, 2], search: 'user' }));

        const first = expectPage(1);
        first.flush({ count: 3, next: `${LIST_URL}?page=2`, previous: null, results: [membership(1), membership(2)] });
        const second = expectPage(2);
        second.flush({ count: 3, next: null, previous: `${LIST_URL}?page=1`, results: [membership(3)] });

        for (const request of [first, second]) {
            expect(request.request.params.get('page_size')).toBe('200');
            expect(request.request.params.get('org_ids')).toBe('1,2');
            expect(request.request.params.get('search')).toBe('user');
        }
        expect((await all).map((row) => row.id)).toEqual([1, 2, 3]);
    });
});
