import { signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { AppTableComponent, TableRow } from '@shared/components';
import { AdminCreateUserResponse, GetRoleResponse, UserRole } from '@shared/models';
import { of } from 'rxjs';

class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}
vi.stubGlobal('ResizeObserver', ResizeObserverStub);

import { PermissionsService } from '../../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../../services/auth/profile.service';
import { ToastService } from '../../../../../services/notifications';
import { AdminUserService } from '../../../services/admin/admin-user.service';
import { MembershipsService } from '../../../services/admin/memberships.service';
import { RolesService } from '../../../services/admin/roles.service';
import { OrgMembersEditorComponent } from './org-members-editor.component';

const ORG_ID = 7;
const SELF_ID = 1;
const CUSTOM_ROLE_ID = 50;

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
        memberships: [],
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
    };
}

function member(id: number, roleId: number, roleName = `role-${roleId}`): AdminCreateUserResponse {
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

const ALL_BUILT_IN_ROLES = [
    role(UserRole.SUPER_ADMIN, 'Super Admin'),
    role(UserRole.ORG_ADMIN, 'Org Admin'),
    role(UserRole.MEMBER, 'Member'),
    role(UserRole.VIEWER, 'Viewer'),
];

function render(
    users: AdminCreateUserResponse[],
    mode: { isEditMode: boolean; organizationId: number | null },
    assignableBuiltInRoles: GetRoleResponse[] = ALL_BUILT_IN_ROLES
) {
    const memberships = {
        list: vi.fn(),
        create: vi.fn(() => of({})),
        updateRole: vi.fn(() => of({})),
        remove: vi.fn(() => of({})),
    };

    TestBed.configureTestingModule({
        providers: [
            { provide: PermissionsService, useValue: { isSuperadmin: true, canInOrg: () => true } },
            { provide: ProfileService, useValue: { currentUserSignal: signal({ id: SELF_ID }) } },
            {
                provide: AdminUserService,
                useValue: { getUsers: () => of({ count: users.length, next: null, previous: null, results: users }) },
            },
            { provide: MembershipsService, useValue: memberships },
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

    const fixture = TestBed.createComponent(OrgMembersEditorComponent);
    fixture.componentRef.setInput('isEditMode', mode.isEditMode);
    fixture.componentRef.setInput('organizationId', mode.organizationId);
    fixture.detectChanges();
    fixture.detectChanges();

    const component = fixture.componentInstance;
    const table = (): AppTableComponent =>
        fixture.debugElement.query(By.directive(AppTableComponent)).componentInstance as AppTableComponent;
    const row = (id: number): TableRow => component.usersTableData().find((r) => r['id'] === id)!;
    // Every user action is followed by change detection, as in the browser, so the table
    // receives fresh row data before the next action.
    const toggle = (id: number): void => {
        table().toggleRow(row(id));
        fixture.detectChanges();
    };
    const toggleAll = (): void => {
        table().toggleAll();
        fixture.detectChanges();
    };
    const pickBulkRole = (roleId: number): void => {
        component.onBulkRoleSelected(roleId);
        fixture.detectChanges();
    };
    const pickRowRole = (id: number, roleId: number): void => {
        component.onRoleSelected(row(id), roleId);
        fixture.detectChanges();
    };
    const search = (term: string): void => {
        component.searchTerm.set(term);
        fixture.detectChanges();
    };
    const commit = (): void => {
        component.commit(ORG_ID).subscribe();
    };
    const selectedRole = (id: number): unknown => component.selectedUsers().find((r) => r['id'] === id)?.['role'];
    const selectedIds = (): number[] =>
        component
            .selectedUsers()
            .map((r) => r['id'] as number)
            .sort((a, b) => a - b);
    const tableSelectedIds = (): unknown[] =>
        table()
            .selectedItems()
            .map((r) => r['id']);

    return {
        fixture,
        component,
        memberships,
        table,
        row,
        toggle,
        toggleAll,
        pickBulkRole,
        pickRowRole,
        commit,
        search,
        selectedRole,
        selectedIds,
        tableSelectedIds,
    };
}

const CREATE_MODE = { isEditMode: false, organizationId: null };
const EDIT_MODE = { isEditMode: true, organizationId: ORG_ID };

describe('OrgMembersEditorComponent "Role for selected" bulk dropdown', () => {
    it('renders next to the search with the assignable roles and no default', () => {
        const { fixture, component } = render([user(SELF_ID), user(2)], CREATE_MODE);
        const element = fixture.nativeElement as HTMLElement;

        expect(element.querySelector('.engage-bar app-select.bulk-role-select')?.textContent).toContain(
            'Role for selected'
        );
        expect(component.roleItems().map((item) => item.value)).not.toContain(UserRole.SUPER_ADMIN);
        expect(component.bulkRoleId()).toBeNull();
    });

    it('leaves newly selected rows role-less until a bulk role is picked', () => {
        const { component, toggle, selectedRole } = render([user(SELF_ID), user(2), user(3)], CREATE_MODE);

        toggle(2);
        toggle(3);

        expect(component.bulkRoleId()).toBeNull();
        expect(selectedRole(2)).toBeNull();
        expect(selectedRole(3)).toBeNull();
        expect(component.hasInvalidRow()).toBe(true);
    });

    it('assigns the bulk role to every selected row after "select all"', () => {
        const { component, row, toggleAll, pickBulkRole, selectedIds } = render(
            [user(SELF_ID), user(2), user(3), user(4)],
            CREATE_MODE
        );

        toggleAll();
        pickBulkRole(UserRole.MEMBER);

        expect(selectedIds()).toEqual([2, 3, 4]);
        expect(component.selectedUsers().every((r) => r['role'] === UserRole.MEMBER)).toBe(true);
        expect([2, 3, 4].map((id) => row(id)['role'])).toEqual([UserRole.MEMBER, UserRole.MEMBER, UserRole.MEMBER]);
        expect(component.hasInvalidRow()).toBe(false);
    });

    it('gives the bulk role to a role-less user selected after the pick', () => {
        const { component, toggle, row, pickBulkRole, selectedRole } = render(
            [user(SELF_ID), user(2), user(3)],
            CREATE_MODE
        );

        toggle(2);
        pickBulkRole(UserRole.VIEWER);
        toggle(3);

        expect(selectedRole(3)).toBe(UserRole.VIEWER);
        expect(row(3)['role']).toBe(UserRole.VIEWER);
        expect(component.hasInvalidRow()).toBe(false);
    });

    it('keeps a manual per-row override when the selection changes later', () => {
        const { toggle, pickBulkRole, pickRowRole, selectedRole } = render(
            [user(SELF_ID), user(2), user(3), user(4)],
            CREATE_MODE
        );

        toggle(2);
        pickBulkRole(UserRole.MEMBER);
        pickRowRole(2, UserRole.VIEWER);
        toggle(3);
        toggle(4);

        expect(selectedRole(2)).toBe(UserRole.VIEWER);
        expect(selectedRole(3)).toBe(UserRole.MEMBER);
        expect(selectedRole(4)).toBe(UserRole.MEMBER);
    });

    it('preserves a manual per-row override when the bulk role is re-picked', () => {
        const { toggle, pickBulkRole, pickRowRole, selectedRole } = render(
            [user(SELF_ID), user(2), user(3)],
            CREATE_MODE
        );

        toggle(2);
        toggle(3);
        pickBulkRole(UserRole.MEMBER);
        pickRowRole(2, UserRole.VIEWER);
        pickBulkRole(UserRole.MEMBER);

        expect(selectedRole(2)).toBe(UserRole.VIEWER);
        expect(selectedRole(3)).toBe(UserRole.MEMBER);
    });

    it('stays usable with nothing selected and applies to rows selected afterwards', () => {
        const { component, toggle, pickBulkRole, selectedRole } = render([user(SELF_ID), user(2)], CREATE_MODE);

        pickBulkRole(CUSTOM_ROLE_ID);
        expect(component.bulkRoleId()).toBe(CUSTOM_ROLE_ID);
        expect(component.selectedUsers()).toEqual([]);

        toggle(2);
        expect(selectedRole(2)).toBe(CUSTOM_ROLE_ID);
    });

    it('never changes the current user row, which edit mode preselects', () => {
        const { row, pickBulkRole, selectedIds, selectedRole } = render(
            [member(SELF_ID, UserRole.ORG_ADMIN), member(2, UserRole.VIEWER)],
            EDIT_MODE
        );
        expect(selectedIds()).toEqual([SELF_ID, 2]);

        pickBulkRole(UserRole.MEMBER);

        expect(selectedRole(SELF_ID)).toBe(UserRole.ORG_ADMIN);
        expect(row(SELF_ID)['role']).toBe(UserRole.ORG_ADMIN);
        expect(selectedRole(2)).toBe(UserRole.VIEWER);
    });

    it('keeps the original role of an existing member that was not selected at bulk time', () => {
        const { toggle, row, pickBulkRole, selectedIds, selectedRole } = render(
            [user(SELF_ID), member(2, UserRole.VIEWER), member(3, UserRole.ORG_ADMIN)],
            EDIT_MODE
        );
        expect(selectedIds()).toEqual([2, 3]);

        toggle(2);
        pickBulkRole(UserRole.MEMBER);
        expect(row(2)['role']).toBe(UserRole.VIEWER);
        expect(selectedRole(3)).toBe(UserRole.ORG_ADMIN);

        toggle(2);
        expect(selectedRole(2)).toBe(UserRole.VIEWER);
    });
});

describe('OrgMembersEditorComponent commit after a bulk role', () => {
    it('creates only new role-less rows and removes deselected members without touching existing roles', () => {
        const { memberships, toggle, pickBulkRole, commit } = render(
            [
                member(SELF_ID, UserRole.ORG_ADMIN),
                member(2, UserRole.VIEWER),
                member(3, UserRole.MEMBER),
                member(4, UserRole.VIEWER),
                user(5),
                user(6),
            ],
            EDIT_MODE
        );
        toggle(4);
        toggle(5);
        pickBulkRole(UserRole.MEMBER);

        commit();

        expect(memberships.updateRole).not.toHaveBeenCalled();
        expect(memberships.create.mock.calls).toEqual([[{ org_id: ORG_ID, user_id: 5, role_id: UserRole.MEMBER }]]);
        expect(memberships.remove.mock.calls).toEqual([[membershipIdOf(4)]]);
    });

    it('keeps the own membership through select all with a bulk role', () => {
        const { memberships, toggleAll, pickBulkRole, commit, selectedIds } = render(
            [member(SELF_ID, UserRole.ORG_ADMIN), member(2, UserRole.MEMBER), user(3)],
            EDIT_MODE
        );
        expect(selectedIds()).toEqual([SELF_ID, 2]);

        toggleAll();
        expect(selectedIds()).toEqual([SELF_ID, 2, 3]);
        pickBulkRole(UserRole.VIEWER);

        commit();

        expect(memberships.updateRole).not.toHaveBeenCalled();
        expect(memberships.create.mock.calls).toEqual([[{ org_id: ORG_ID, user_id: 3, role_id: UserRole.VIEWER }]]);
        expect(memberships.remove).not.toHaveBeenCalled();
    });

    it('keeps the own membership through deselect all', () => {
        const { memberships, toggleAll, commit, selectedIds, tableSelectedIds } = render(
            [member(SELF_ID, UserRole.ORG_ADMIN), member(2, UserRole.MEMBER), member(3, UserRole.VIEWER)],
            EDIT_MODE
        );

        toggleAll();
        expect(selectedIds()).toEqual([SELF_ID]);
        expect(tableSelectedIds()).toEqual([SELF_ID]);

        commit();

        expect(memberships.updateRole).not.toHaveBeenCalled();
        expect(memberships.create).not.toHaveBeenCalled();
        expect(memberships.remove.mock.calls).toEqual([[membershipIdOf(2)], [membershipIdOf(3)]]);
    });
});

describe('OrgMembersEditorComponent selection sync with the table', () => {
    it('adds a role-picked unselected row to the existing selection instead of replacing it', () => {
        const { toggle, pickRowRole, selectedIds, selectedRole, tableSelectedIds } = render(
            [user(SELF_ID), user(2), user(3), user(4), user(5)],
            CREATE_MODE
        );
        toggle(2);
        toggle(3);
        toggle(4);

        pickRowRole(5, UserRole.VIEWER);

        expect(selectedIds()).toEqual([2, 3, 4, 5]);
        expect(tableSelectedIds()).toEqual([2, 3, 4, 5]);
        expect(selectedRole(5)).toBe(UserRole.VIEWER);
    });

    it('keeps the preselected members in edit mode when another row gets a role', () => {
        const { toggle, pickRowRole, selectedIds, tableSelectedIds } = render(
            [user(SELF_ID), member(2, UserRole.VIEWER), user(3), user(4)],
            EDIT_MODE
        );
        toggle(3);

        pickRowRole(4, UserRole.MEMBER);

        expect(selectedIds()).toEqual([2, 3, 4]);
        expect(tableSelectedIds()).toEqual([2, 3, 4]);
    });

    it('selects rows again after deselect all', () => {
        const { toggle, toggleAll, pickRowRole, selectedIds, tableSelectedIds } = render(
            [user(SELF_ID), user(2), user(3), user(4)],
            CREATE_MODE
        );
        toggle(2);
        toggle(3);
        toggleAll();
        toggleAll();
        expect(selectedIds()).toEqual([]);

        toggle(3);
        expect(selectedIds()).toEqual([3]);
        expect(tableSelectedIds()).toEqual([3]);

        pickRowRole(4, UserRole.MEMBER);
        expect(selectedIds()).toEqual([3, 4]);
        expect(tableSelectedIds()).toEqual([3, 4]);
    });
});

describe('OrgMembersEditorComponent search', () => {
    it('keeps members hidden by the search selected, so Save removes nobody', () => {
        const { component, memberships, table, pickRowRole, search, commit, selectedIds, tableSelectedIds } = render(
            [member(SELF_ID, UserRole.ORG_ADMIN), member(2, UserRole.VIEWER), member(3, UserRole.MEMBER), user(4)],
            EDIT_MODE
        );
        pickRowRole(4, UserRole.MEMBER);
        expect(selectedIds()).toEqual([SELF_ID, 2, 3, 4]);

        search('user 3');
        expect(
            table()
                .filteredData()
                .map((row) => row['id'])
        ).toEqual([3]);
        expect(selectedIds()).toEqual([SELF_ID, 2, 3, 4]);
        expect(tableSelectedIds()).toEqual([SELF_ID, 2, 3, 4]);
        expect(component.selectedUsers().length).toBe(4);

        search('');
        expect(selectedIds()).toEqual([SELF_ID, 2, 3, 4]);
        expect(tableSelectedIds()).toEqual([SELF_ID, 2, 3, 4]);

        commit();
        expect(memberships.remove).not.toHaveBeenCalled();
        expect(memberships.updateRole).not.toHaveBeenCalled();
        expect(memberships.create.mock.calls).toEqual([[{ org_id: ORG_ID, user_id: 4, role_id: UserRole.MEMBER }]]);
    });

    it('selects all visible rows during a search and keeps the hidden selection afterwards', () => {
        const { row, toggleAll, pickBulkRole, search, selectedIds, tableSelectedIds } = render(
            [member(SELF_ID, UserRole.ORG_ADMIN), member(2, UserRole.MEMBER), user(3), user(4)],
            EDIT_MODE
        );

        search('user 3');
        toggleAll();
        expect(selectedIds()).toEqual([SELF_ID, 2, 3]);

        pickBulkRole(UserRole.VIEWER);
        expect(row(2)['role']).toBe(UserRole.MEMBER);
        expect(row(SELF_ID)['role']).toBe(UserRole.ORG_ADMIN);

        toggleAll();
        expect(selectedIds()).toEqual([SELF_ID, 2]);

        search('');
        expect(selectedIds()).toEqual([SELF_ID, 2]);
        expect(tableSelectedIds()).toEqual([SELF_ID, 2]);
    });
});

describe('OrgMembersEditorComponent member whose role is above the assignable roles', () => {
    // The caller may grant only Member (shown as "Editor") and Viewer; user 2 already holds Org Admin.
    const ASSIGNABLE_BELOW_ORG_ADMIN = [role(UserRole.MEMBER, 'Member'), role(UserRole.VIEWER, 'Viewer')];
    const USERS = [user(SELF_ID), member(2, UserRole.ORG_ADMIN, 'Org Admin'), member(3, UserRole.VIEWER, 'Viewer')];

    function normalizedText(element: Element): string {
        return (element.textContent ?? '').replace(/\s+/g, ' ').trim();
    }

    function rowRoleSelect(fixture: { nativeElement: HTMLElement }, email: string): HTMLElement {
        const rowElement = [...fixture.nativeElement.querySelectorAll('.table-row')].find((element) =>
            element.textContent?.includes(email)
        )!;
        return rowElement.querySelector('app-select') as HTMLElement;
    }

    function openOptions(fixture: { detectChanges(): void }, select: HTMLElement): HTMLButtonElement[] {
        (select.querySelector('[data-test="select-trigger"]') as HTMLButtonElement).click();
        fixture.detectChanges();
        return [...document.querySelectorAll<HTMLButtonElement>('[data-test="select-option"]')];
    }

    afterEach(() => {
        document.querySelectorAll('.cdk-overlay-container').forEach((container) => (container.innerHTML = ''));
    });

    it('shows the role name, not its id or the placeholder, in the chip and in the row', () => {
        const { fixture } = render(USERS, EDIT_MODE, ASSIGNABLE_BELOW_ORG_ADMIN);
        const element = fixture.nativeElement as HTMLElement;

        expect({
            chips: [...element.querySelectorAll('.role-chip')].map(normalizedText),
            rowRole: normalizedText(rowRoleSelect(fixture, 'user2@example.com').querySelector('.selector__text')!),
        }).toEqual({ chips: ['Org Admin 1', 'Viewer 1'], rowRole: 'Org Admin' });
    });

    it('offers that role only as a disabled option in the row, and not in "Role for selected"', () => {
        const { fixture } = render(USERS, EDIT_MODE, ASSIGNABLE_BELOW_ORG_ADMIN);
        const element = fixture.nativeElement as HTMLElement;

        const rowOptions = openOptions(fixture, rowRoleSelect(fixture, 'user2@example.com'));
        const optionStates = rowOptions.map((option) => [normalizedText(option), option.disabled]);
        expect(optionStates.sort()).toEqual([
            ['Editor', false],
            ['Org Admin', true],
            ['Viewer', false],
        ]);
        (document.querySelector('.cdk-overlay-backdrop') as HTMLElement | null)?.click();
        fixture.detectChanges();
        document.querySelectorAll('.cdk-overlay-container').forEach((container) => (container.innerHTML = ''));

        const bulkOptions = openOptions(fixture, element.querySelector('app-select.bulk-role-select') as HTMLElement);
        expect(bulkOptions.map(normalizedText)).toEqual(['Editor', 'Viewer']);
    });
});
