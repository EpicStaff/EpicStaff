import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { TestBed } from '@angular/core/testing';
import { AdminCreateUserResponse, UserDeleteReport } from '@shared/models';
import { firstValueFrom } from 'rxjs';

import { ConfigService } from '../../../../services/config';
import { AdminUserService } from './admin-user.service';

const REPORT: UserDeleteReport = { user_id: 42, affected_resources: {} };

describe('AdminUserService.deleteUser', () => {
    let service: AdminUserService;
    let httpMock: HttpTestingController;

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminUserService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('sends a dry run without a body and a real delete with the verification phrase', () => {
        service.deleteUser(42, true).subscribe();
        service.deleteUser(42, false, 'delete-jane@example.com').subscribe();

        const dryRun = httpMock.expectOne('/api/admin/users/42/?dry_run=true');
        const realDelete = httpMock.expectOne('/api/admin/users/42/?dry_run=false');
        expect([dryRun.request.method, realDelete.request.method]).toEqual(['DELETE', 'DELETE']);
        expect(dryRun.request.body).toBeNull();
        expect(realDelete.request.body).toEqual({ verification_phrase: 'delete-jane@example.com' });
        dryRun.flush(REPORT);
        realDelete.flush(REPORT);
    });
});

describe('AdminUserService.getAllUsers', () => {
    const LIST_URL = '/api/admin/users/';
    let service: AdminUserService;
    let httpMock: HttpTestingController;

    function user(id: number): AdminCreateUserResponse {
        return {
            id,
            email: `user${id}@example.com`,
            avatar_url: '',
            display_name: `User ${id}`,
            is_superadmin: false,
            is_active: true,
            last_login: null,
            memberships: [],
            created_at: '2026-01-01T00:00:00Z',
            updated_at: '2026-01-01T00:00:00Z',
        };
    }

    function expectPage(page: number): TestRequest {
        return httpMock.expectOne((request) => request.url === LIST_URL && request.params.get('page') === String(page));
    }

    beforeEach(() => {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
            ],
        });
        service = TestBed.inject(AdminUserService);
        httpMock = TestBed.inject(HttpTestingController);
    });

    afterEach(() => httpMock.verify());

    it('follows the pages until the last one and keeps the filters on each page', async () => {
        const all = firstValueFrom(service.getAllUsers({ orgIds: [1], search: 'user' }));

        const first = expectPage(1);
        first.flush({ count: 3, next: `${LIST_URL}?page=2`, previous: null, results: [user(1), user(2)] });
        const second = expectPage(2);
        second.flush({ count: 3, next: null, previous: `${LIST_URL}?page=1`, results: [user(3)] });

        for (const request of [first, second]) {
            expect(request.request.params.get('page_size')).toBe('200');
            expect(request.request.params.get('org_ids')).toBe('1');
            expect(request.request.params.get('search')).toBe('user');
        }
        expect((await all).map((listed) => listed.id)).toEqual([1, 2, 3]);
    });
});
