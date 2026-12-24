import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { AdminCreateUserResponse, GetRoleResponse, UserRole } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../services/auth/profile.service';
import { ConfigService } from '../../../../../services/config';
import { ToastService } from '../../../../../services/notifications';
import { AdminUserService } from '../../../services/admin/admin-user.service';
import { RolesService } from '../../../services/admin/roles.service';
import { OrgMembersEditorComponent } from './org-members-editor.component';

// jsdom has no ResizeObserver; the overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const ORG_ID = 7;
const SELF_ID = 1;
const MEMBERSHIPS_URL = '/api/admin/memberships/';

function role(id: number, name: string): GetRoleResponse {
    return {
        id,
        name,
        description: null,
        is_built_in: true,
        scope: 'global',
        org_id: null,
        org: null,
        assigned_count: 0,
        permissions: [],
    };
}

/** Membership ids are derived from the user id so assertions can name them. */
function membershipIdOf(userId: number): number {
    return 100 + userId;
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

function member(id: number, roleId: number, roleName: string): AdminCreateUserResponse {
    return {
        ...user(id),
        memberships: [
            {
                id: membershipIdOf(id),
                organization: { id: ORG_ID, name: 'Acme' },
                role: { id: roleId, name: roleName },
                joined_at: '2026-01-01T00:00:00Z',
            },
        ],
    };
}

const SELF_ADMIN = member(SELF_ID, UserRole.ORG_ADMIN, 'Org Admin');

interface SentRequest {
    method: string;
    url: string;
    body: unknown;
}

function added(userId: number, roleId: number): SentRequest {
    return { method: 'POST', url: MEMBERSHIPS_URL, body: { org_id: ORG_ID, user_id: userId, role_id: roleId } };
}

function removed(userId: number): SentRequest {
    return { method: 'DELETE', url: `${MEMBERSHIPS_URL}${membershipIdOf(userId)}/`, body: null };
}

const ALL_BUILT_IN_ROLES = [
    role(UserRole.SUPER_ADMIN, 'Super Admin'),
    role(UserRole.ORG_ADMIN, 'Org Admin'),
    role(UserRole.MEMBER, 'Member'),
    role(UserRole.VIEWER, 'Viewer'),
];

const CREATE_MODE = { isEditMode: false, organizationId: null };
const EDIT_MODE = { isEditMode: true, organizationId: ORG_ID };

describe('OrgMembersEditorComponent', () => {
    let fixture: ComponentFixture<OrgMembersEditorComponent>;
    let element: HTMLElement;
    let http: HttpTestingController;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    function render(
        users: AdminCreateUserResponse[],
        mode: { isEditMode: boolean; organizationId: number | null },
        assignableBuiltInRoles: GetRoleResponse[] = ALL_BUILT_IN_ROLES
    ) {
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } },
                { provide: PermissionsService, useValue: { isSuperadmin: true, canInOrg: () => true } },
                { provide: ProfileService, useValue: { currentUserSignal: signal({ id: SELF_ID }) } },
                {
                    provide: AdminUserService,
                    useValue: {
                        getUsers: () => of({ count: users.length, next: null, previous: null, results: users }),
                    },
                },
                {
                    provide: RolesService,
                    useValue: {
                        loadAssignableRoles: () =>
                            of({
                                built_in_roles: assignableBuiltInRoles,
                                results: [],
                                count: 0,
                                next: null,
                                previous: null,
                            }),
                    },
                },
                { provide: ToastService, useValue: { error: vi.fn() } },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(OrgMembersEditorComponent);
        fixture.componentRef.setInput('isEditMode', mode.isEditMode);
        fixture.componentRef.setInput('organizationId', mode.organizationId);
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function rowOf(userId: number): HTMLElement {
        return Array.from(element.querySelectorAll<HTMLElement>('.table-row')).find(
            (row) => row.querySelector('.user-email')?.textContent?.trim() === `user${userId}@example.com`
        )!;
    }

    function visibleEmails(): string[] {
        return Array.from(element.querySelectorAll('.table-row .user-email')).map(
            (email) => email.textContent?.trim() ?? ''
        );
    }

    function toggle(userId: number): void {
        rowOf(userId).querySelector<HTMLInputElement>('.table-cell.checkbox input[type="checkbox"]')!.click();
        settle();
    }

    function toggleAll(): void {
        element.querySelector<HTMLInputElement>('.table-header .table-cell.checkbox input[type="checkbox"]')!.click();
        settle();
    }

    function openSelect(trigger: HTMLButtonElement): void {
        trigger.click();
        settle();
    }

    function optionNames(): string[] {
        return Array.from(document.querySelectorAll('.selector__option .selector__text')).map(
            (name) => name.textContent?.trim() ?? ''
        );
    }

    function chooseOption(name: string): void {
        Array.from(document.querySelectorAll<HTMLElement>('.selector__option'))
            .find((option) => option.querySelector('.selector__text')?.textContent?.trim() === name)!
            .click();
        settle();
    }

    function bulkRoleTrigger(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.bulk-role-select .selector__btn')!;
    }

    function pickBulkRole(name: string): void {
        openSelect(bulkRoleTrigger());
        chooseOption(name);
    }

    function pickRowRole(userId: number, name: string): void {
        openSelect(rowOf(userId).querySelector<HTMLButtonElement>('app-select .selector__btn')!);
        chooseOption(name);
    }

    function search(term: string): void {
        const input = element.querySelector<HTMLInputElement>('app-search input')!;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        settle();
    }

    /** Commits for the organization the way the dialog does on Save; returns every request it sent, in order. */
    function commit(): SentRequest[] {
        const sent: SentRequest[] = [];
        fixture.componentInstance.commit(ORG_ID).subscribe();
        for (let pending = http.match(() => true); pending.length; pending = http.match(() => true)) {
            for (const request of pending) {
                sent.push({ method: request.request.method, url: request.request.url, body: request.request.body });
                request.flush(null);
            }
        }
        return sent;
    }

    it('offers the assignable roles without Super Admin in the "Role for selected" dropdown', () => {
        render([user(SELF_ID), user(2)], CREATE_MODE);

        openSelect(bulkRoleTrigger());

        expect(optionNames()).toEqual(['Org Admin', 'Editor', 'Viewer']);
    });

    it('blocks saving while a selected user has no role, until a bulk role is picked', () => {
        render([user(SELF_ID), user(2), user(3)], CREATE_MODE);

        toggle(2);
        toggle(3);
        expect(fixture.componentInstance.hasInvalidRow()).toBe(true);

        pickBulkRole('Editor');
        expect(fixture.componentInstance.hasInvalidRow()).toBe(false);
    });

    it('gives a bulk role picked before any selection to the users selected afterwards', () => {
        render([user(SELF_ID), user(2), user(3)], CREATE_MODE);

        pickBulkRole('Viewer');
        toggle(2);

        expect(commit()).toEqual([added(2, UserRole.VIEWER)]);
    });

    it('keeps a role picked on a row through later selections and a re-picked bulk role', () => {
        render([user(SELF_ID), user(2), user(3)], CREATE_MODE);

        toggle(2);
        pickBulkRole('Editor');
        pickRowRole(2, 'Viewer');
        toggle(3);
        pickBulkRole('Editor');

        expect(commit()).toEqual([added(2, UserRole.VIEWER), added(3, UserRole.MEMBER)]);
    });

    it('adds new users with the bulk role and removes deselected members, leaving existing roles alone', () => {
        render(
            [SELF_ADMIN, member(2, UserRole.VIEWER, 'Viewer'), member(3, UserRole.MEMBER, 'Member'), user(4)],
            EDIT_MODE
        );

        toggle(2);
        toggle(3);
        toggle(4);
        pickBulkRole('Editor');
        // Selected again after the pick, the member keeps the Viewer role instead of taking the bulk role.
        toggle(2);

        expect(commit()).toEqual([added(4, UserRole.MEMBER), removed(3)]);
    });

    it('selects all users except the current one, who keeps their own membership and role', () => {
        render([SELF_ADMIN, member(2, UserRole.MEMBER, 'Member'), user(3)], EDIT_MODE);

        toggleAll();
        pickBulkRole('Viewer');

        expect(commit()).toEqual([added(3, UserRole.VIEWER)]);
    });

    it('keeps the current user\'s own membership through "deselect all"', () => {
        render([SELF_ADMIN, member(2, UserRole.MEMBER, 'Member'), member(3, UserRole.VIEWER, 'Viewer')], EDIT_MODE);

        toggleAll();

        expect(commit()).toEqual([removed(2), removed(3)]);
    });

    it('adds an unselected user to the selection when a role is picked on their row', () => {
        render([SELF_ADMIN, member(2, UserRole.VIEWER, 'Viewer'), user(3), user(4)], EDIT_MODE);

        toggle(3);
        pickRowRole(3, 'Editor');
        pickRowRole(4, 'Viewer');

        expect(commit()).toEqual([added(3, UserRole.MEMBER), added(4, UserRole.VIEWER)]);
    });

    it('selects rows again after "deselect all"', () => {
        render([user(SELF_ID), user(2), user(3), user(4)], CREATE_MODE);
        toggle(2);
        toggle(3);
        toggleAll();
        toggleAll();

        toggle(3);
        pickBulkRole('Editor');
        pickRowRole(4, 'Viewer');

        expect(commit()).toEqual([added(3, UserRole.MEMBER), added(4, UserRole.VIEWER)]);
    });

    it('keeps members hidden by the search selected, so saving removes nobody', () => {
        render(
            [SELF_ADMIN, member(2, UserRole.VIEWER, 'Viewer'), member(3, UserRole.MEMBER, 'Member'), user(4)],
            EDIT_MODE
        );
        pickRowRole(4, 'Editor');

        search('user 3');
        expect(visibleEmails()).toEqual(['user3@example.com']);
        search('');

        expect(commit()).toEqual([added(4, UserRole.MEMBER)]);
    });

    it('selects only the users the search shows when "select all" is used during a search', () => {
        render([SELF_ADMIN, member(2, UserRole.MEMBER, 'Member'), user(3), user(4)], EDIT_MODE);

        search('user 3');
        toggleAll();
        pickBulkRole('Viewer');
        search('');

        expect(commit()).toEqual([added(3, UserRole.VIEWER)]);
    });

    describe('member whose role is above the assignable roles', () => {
        // The caller may grant only Member (shown as "Editor") and Viewer; user 2 already holds Org Admin.
        const ASSIGNABLE_BELOW_ORG_ADMIN = [role(UserRole.MEMBER, 'Member'), role(UserRole.VIEWER, 'Viewer')];
        const USERS = [user(SELF_ID), member(2, UserRole.ORG_ADMIN, 'Org Admin'), member(3, UserRole.VIEWER, 'Viewer')];

        function normalizedText(node: Element): string {
            return (node.textContent ?? '').replace(/\s+/g, ' ').trim();
        }

        function rowRoleTrigger(userId: number): HTMLButtonElement {
            return rowOf(userId).querySelector<HTMLButtonElement>('app-select .selector__btn')!;
        }

        it('shows the role name, not its id or the placeholder, in the chip and in the row', () => {
            render(USERS, EDIT_MODE, ASSIGNABLE_BELOW_ORG_ADMIN);

            expect({
                chips: Array.from(element.querySelectorAll('.role-chip')).map(normalizedText),
                rowRole: normalizedText(rowRoleTrigger(2).querySelector('.selector__text')!),
            }).toEqual({ chips: ['Org Admin 1', 'Viewer 1'], rowRole: 'Org Admin' });
        });

        it('offers that role only as a disabled option in the row, and not in "Role for selected"', () => {
            render(USERS, EDIT_MODE, ASSIGNABLE_BELOW_ORG_ADMIN);

            openSelect(rowRoleTrigger(2));
            const rowOptions = Array.from(document.querySelectorAll<HTMLButtonElement>('.selector__option'));
            expect(rowOptions.map((option) => [normalizedText(option), option.disabled]).sort()).toEqual([
                ['Editor', false],
                ['Org Admin', true],
                ['Viewer', false],
            ]);
            openSelect(rowRoleTrigger(2)); // a second click closes it

            openSelect(bulkRoleTrigger());
            expect(optionNames()).toEqual(['Editor', 'Viewer']);
        });
    });
});
