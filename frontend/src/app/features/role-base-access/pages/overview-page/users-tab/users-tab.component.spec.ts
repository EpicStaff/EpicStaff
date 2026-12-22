import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting, TestRequest } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService, TableRow } from '@shared/components';
import {
    ActionCode,
    AdminCreateUserResponse,
    AdminMembershipRow,
    Organization,
    OrgCapability,
    ResourceCode,
} from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { API_URL, ORGANIZATION_A, ORGANIZATION_B } from '../../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../../services/config';
import { ToastService } from '../../../../../services/notifications';
import { UsersTabComponent } from './users-tab.component';

const MEMBERSHIPS_URL = '/api/admin/memberships/';
const USERS_URL = '/api/admin/users/';
const ORGANIZATIONS_URL = '/api/admin/organizations/';
/** The server's default page size for admin lists. */
const SERVER_PAGE_SIZE = 50;
/** The search box waits this long before it asks for the list; taken from the component, not a product limit. */
const SEARCH_DEBOUNCE_MS = 300;

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function membership(
    id: number,
    userId: number,
    org: Organization,
    email = `user${userId}@example.com`
): AdminMembershipRow {
    return {
        id,
        user: {
            id: userId,
            email,
            display_name: null,
            avatar_url: null,
            is_superadmin: false,
            is_active: true,
            last_login: null,
        },
        role: { id: 3, name: 'Member' },
        org,
        joined_at: '2026-01-01T00:00:00Z',
    };
}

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

function range(from: number, to: number): number[] {
    return Array.from({ length: to - from + 1 }, (_, index) => from + index);
}

/** A delegated admin who can read and delete memberships in `organizations`. */
function adminCapabilities(...organizations: Organization[]): OrgCapability[] {
    return organizations.map((org) => ({
        org,
        role: { id: 2, name: 'Admin' },
        permissions: {
            [ResourceCode.Memberships]: [ActionCode.Read, ActionCode.Delete],
        } as OrgCapability['permissions'],
    }));
}

describe('UsersTabComponent', () => {
    let fixture: ComponentFixture<UsersTabComponent>;
    let http: HttpTestingController;
    const confirm = vi.fn(() => of(true));

    beforeEach(() => {
        vi.useFakeTimers();
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        confirm.mockClear();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: API_URL } as unknown as ConfigService },
                { provide: ConfirmationDialogService, useValue: { confirm } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
    });

    afterEach(() => {
        fixture.destroy();
        vi.unstubAllGlobals();
        vi.useRealTimers();
        localStorage.clear();
        http.verify();
    });

    async function render(): Promise<void> {
        fixture = TestBed.createComponent(UsersTabComponent);
        fixture.detectChanges();
        await vi.advanceTimersByTimeAsync(SEARCH_DEBOUNCE_MS);
    }

    function expectPage(url: string, page: number): TestRequest {
        return http.expectOne(
            (request) => request.url === url && request.method === 'GET' && request.params.get('page') === String(page)
        );
    }

    function answer<T>(request: TestRequest, results: T[], hasNext: boolean): void {
        request.flush({
            count: results.length,
            next: hasNext ? `${request.request.url}?next` : null,
            previous: null,
            results,
        });
        fixture.detectChanges();
    }

    function shownUserIds(): number[] {
        return fixture.componentInstance.usersData().map((row) => row['id'] as number);
    }

    function rowOf(userId: number): TableRow {
        return fixture.componentInstance.usersData().find((row) => row['id'] === userId)!;
    }

    it('shows every user when the memberships the admin can read are more than one server page', async () => {
        TestBed.inject(PermissionsService).applyOrgPermissions({
            is_superadmin: false,
            orgs: adminCapabilities(ORGANIZATION_A, ORGANIZATION_B),
        });
        await render();

        answer(
            expectPage(MEMBERSHIPS_URL, 1),
            range(1, SERVER_PAGE_SIZE).map((id) => membership(id, id, ORGANIZATION_A)),
            true
        );
        answer(
            expectPage(MEMBERSHIPS_URL, 2),
            [membership(51, 51, ORGANIZATION_A), membership(52, 1, ORGANIZATION_B)],
            false
        );

        expect(shownUserIds()).toEqual(range(1, 51));
        expect(rowOf(1)['organization']).toEqual([ORGANIZATION_A.id, ORGANIZATION_B.id]);
    });

    it('shows every user to a superadmin when the users are more than one server page', async () => {
        TestBed.inject(PermissionsService).applyOrgPermissions({ is_superadmin: true, permissions: '*' });
        await render();
        http.expectOne((request) => request.url === ORGANIZATIONS_URL).flush({
            count: 0,
            next: null,
            previous: null,
            results: [],
        });

        answer(expectPage(USERS_URL, 1), range(1, SERVER_PAGE_SIZE).map(user), true);
        answer(expectPage(USERS_URL, 2), [user(51)], false);

        expect(shownUserIds()).toEqual(range(1, 51));
    });

    it('removes the user from every organization where the admin can delete, even outside the org filter', async () => {
        TestBed.inject(PermissionsService).applyOrgPermissions({
            is_superadmin: false,
            orgs: adminCapabilities(ORGANIZATION_A, ORGANIZATION_B),
        });
        await render();
        answer(expectPage(MEMBERSHIPS_URL, 1), [membership(5, 5, ORGANIZATION_A)], false);
        fixture.componentInstance.onFilterChange({ key: 'organization', values: [ORGANIZATION_A.id] });
        fixture.detectChanges();
        await vi.advanceTimersByTimeAsync(0);
        answer(expectPage(MEMBERSHIPS_URL, 1), [membership(5, 5, ORGANIZATION_A)], false);

        fixture.componentInstance.onRemoveFromMyOrgs(rowOf(5));
        const lookup = expectPage(MEMBERSHIPS_URL, 1);
        expect(lookup.request.params.get('search')).toBe('user5@example.com');
        expect(lookup.request.params.has('org_ids')).toBe(false);
        answer(
            lookup,
            [
                membership(5, 5, ORGANIZATION_A),
                membership(105, 5, ORGANIZATION_B),
                membership(99, 99, ORGANIZATION_A, 'xuser5@example.com'),
            ],
            false
        );

        expect(confirm).toHaveBeenCalledWith(expect.objectContaining({ message: expect.stringContaining('A, B') }));
        http.expectOne({ method: 'DELETE', url: `${MEMBERSHIPS_URL}5/` }).flush(null);
        http.expectOne({ method: 'DELETE', url: `${MEMBERSHIPS_URL}105/` }).flush(null);
        fixture.detectChanges();
        await vi.advanceTimersByTimeAsync(0);
        answer(expectPage(MEMBERSHIPS_URL, 1), [], false);
    });
});
