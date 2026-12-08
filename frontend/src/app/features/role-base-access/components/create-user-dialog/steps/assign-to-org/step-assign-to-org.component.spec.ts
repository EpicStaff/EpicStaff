import { ComponentFixture, TestBed } from '@angular/core/testing';
import { FullMembership, GetRoleResponse, Organization, ResourceCode, UserRole } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../../../services/auth/permissions.service';
import { RolesService } from '../../../../services/admin/roles.service';
import { StepAssignToOrgComponent } from './step-assign-to-org.component';

// jsdom has no ResizeObserver; the overflow directives only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

const ALPHA_ID = 10;
const BETA_ID = 20;
/** The actor may add members here but cannot read its roles, so its rows have no role options. */
const NO_ROLES_ID = 30;
/** The actor may not add members here, so the org is not listed. */
const LOCKED_ID = 40;
const ALPHA_CUSTOM_ROLE_ID = 60;
const BETA_CUSTOM_ROLE_ID = 70;

const ORGANIZATIONS: Organization[] = [
    { id: ALPHA_ID, name: 'Alpha' },
    { id: BETA_ID, name: 'Beta' },
    { id: NO_ROLES_ID, name: 'No roles' },
    { id: LOCKED_ID, name: 'Locked' },
];

function role(id: number, name: string, orgId: number | null = null): GetRoleResponse {
    return {
        id,
        name,
        description: null,
        is_built_in: orgId === null,
        scope: orgId === null ? 'global' : 'org',
        org_id: orgId,
        org: orgId === null ? null : { id: orgId, name: `org-${orgId}` },
        assigned_count: 0,
        permissions: [],
    };
}

function membership(orgId: number, roleId: number): FullMembership {
    return {
        id: 100 + orgId,
        organization: { id: orgId, name: `org-${orgId}` },
        role: { id: roleId, name: `role-${roleId}` },
        joined_at: '2026-01-01T00:00:00Z',
    };
}

function canInOrg(orgId: number, resource: ResourceCode): boolean {
    if (orgId === LOCKED_ID) return false;
    if (orgId === NO_ROLES_ID) return resource !== ResourceCode.Roles;
    return true;
}

/** Built-ins as the backend lists them: ordered by name. */
const ALL_BUILT_INS: GetRoleResponse[] = [
    role(UserRole.MEMBER, 'Member'),
    role(UserRole.ORG_ADMIN, 'Org Admin'),
    role(UserRole.SUPER_ADMIN, 'Super Admin'),
    role(UserRole.VIEWER, 'Viewer'),
];

describe('StepAssignToOrgComponent', () => {
    let fixture: ComponentFixture<StepAssignToOrgComponent>;
    let element: HTMLElement;

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    function render(
        options: {
            isEditMode?: boolean;
            memberships?: FullMembership[];
            disabled?: boolean;
            /** Per-org built-ins, for an actor whose assignable roles differ between orgs. */
            builtInsByOrg?: Map<number, GetRoleResponse[]>;
        } = {}
    ): void {
        TestBed.configureTestingModule({
            providers: [
                { provide: PermissionsService, useValue: { canInOrg } },
                {
                    provide: RolesService,
                    useValue: {
                        loadAssignableRoles: (orgId: number) =>
                            of({
                                built_in_roles: options.builtInsByOrg?.get(orgId) ?? ALL_BUILT_INS,
                                results: [
                                    role(ALPHA_CUSTOM_ROLE_ID, 'Alpha reviewer', ALPHA_ID),
                                    role(BETA_CUSTOM_ROLE_ID, 'Beta reviewer', BETA_ID),
                                ],
                                count: 2,
                                next: null,
                                previous: null,
                            }),
                    },
                },
            ],
        });

        fixture = TestBed.createComponent(StepAssignToOrgComponent);
        fixture.componentRef.setInput('organizations', ORGANIZATIONS);
        fixture.componentRef.setInput('existingMemberships', options.memberships ?? []);
        fixture.componentRef.setInput('isEditMode', options.isEditMode ?? false);
        fixture.componentRef.setInput('disabled', options.disabled ?? false);
        element = fixture.nativeElement as HTMLElement;
        settle();
    }

    function settle(): void {
        fixture.detectChanges();
        TestBed.tick();
        fixture.detectChanges();
    }

    function rowOf(orgId: number): HTMLElement {
        const name = ORGANIZATIONS.find((organization) => organization.id === orgId)!.name;
        return Array.from(element.querySelectorAll<HTMLElement>('.table-row')).find(
            (row) => row.querySelector('.org-name')?.textContent?.trim() === name
        )!;
    }

    function shownOrganizations(): string[] {
        return Array.from(element.querySelectorAll('.table-row .org-name')).map(
            (name) => name.textContent?.trim() ?? ''
        );
    }

    function checkbox(orgId: number): HTMLInputElement {
        return rowOf(orgId).querySelector<HTMLInputElement>('.table-cell.checkbox input[type="checkbox"]')!;
    }

    function toggle(orgId: number): void {
        checkbox(orgId).click();
        settle();
    }

    function toggleAll(): void {
        element.querySelector<HTMLInputElement>('.table-header .table-cell.checkbox input[type="checkbox"]')!.click();
        settle();
    }

    function bulkRoleTrigger(): HTMLButtonElement {
        return element.querySelector<HTMLButtonElement>('.bulk-role-select .selector__btn')!;
    }

    function rowRoleTrigger(orgId: number): HTMLButtonElement {
        return rowOf(orgId).querySelector<HTMLButtonElement>('app-select .selector__btn')!;
    }

    function clickTrigger(trigger: HTMLButtonElement): void {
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

    function pickBulkRole(name: string): void {
        clickTrigger(bulkRoleTrigger());
        chooseOption(name);
    }

    function pickRowRole(orgId: number, name: string): void {
        clickTrigger(rowRoleTrigger(orgId));
        chooseOption(name);
    }

    function search(term: string): void {
        const input = element.querySelector<HTMLInputElement>('app-search input')!;
        input.value = term;
        input.dispatchEvent(new Event('input'));
        settle();
    }

    /** What the dialog saves: the selected organizations with their roles. */
    function assignments() {
        return [...fixture.componentInstance.getAssignments()].sort((a, b) => a.orgId - b.orgId);
    }

    it('lists only orgs the actor may add members to and applies a bulk role only where the actor may assign it', () => {
        // The actor is capped at Member/Viewer in Alpha but may assign Org Admin in Beta.
        render({
            isEditMode: true,
            memberships: [membership(ALPHA_ID, UserRole.VIEWER)],
            builtInsByOrg: new Map([
                [ALPHA_ID, [role(UserRole.MEMBER, 'Member'), role(UserRole.VIEWER, 'Viewer')]],
                [BETA_ID, ALL_BUILT_INS],
            ]),
        });
        expect(shownOrganizations()).toEqual(['Alpha', 'Beta', 'No roles']);

        clickTrigger(bulkRoleTrigger());
        expect(optionNames()).toEqual(['Editor', 'Org Admin', 'Viewer']);
        chooseOption('Org Admin');

        toggle(BETA_ID);

        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: UserRole.VIEWER },
            { orgId: BETA_ID, roleId: UserRole.ORG_ADMIN },
        ]);
    });

    it('applies the bulk role only to selected orgs where it is a valid choice', () => {
        render();
        toggle(ALPHA_ID);
        toggle(BETA_ID);
        toggle(NO_ROLES_ID);

        pickBulkRole('Editor');

        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: UserRole.MEMBER },
            { orgId: BETA_ID, roleId: UserRole.MEMBER },
        ]);
        // The org without role options is still selected without a role.
        expect(fixture.componentInstance.hasInvalidRow()).toBe(true);
    });

    it('gives a bulk role picked before any selection to the orgs selected afterwards, where it is valid', () => {
        render();

        pickBulkRole('Viewer');
        toggle(BETA_ID);
        toggle(NO_ROLES_ID);

        expect(assignments()).toEqual([{ orgId: BETA_ID, roleId: UserRole.VIEWER }]);
    });

    it('keeps a role picked on a row through later selections and a re-picked bulk role', () => {
        render();
        toggle(ALPHA_ID);
        pickBulkRole('Editor');
        pickRowRole(ALPHA_ID, 'Alpha reviewer');
        toggle(BETA_ID);
        pickBulkRole('Editor');

        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: ALPHA_CUSTOM_ROLE_ID },
            { orgId: BETA_ID, roleId: UserRole.MEMBER },
        ]);
    });

    it('does not change the role of an existing membership through the bulk role', () => {
        render({
            isEditMode: true,
            memberships: [membership(ALPHA_ID, UserRole.VIEWER), membership(BETA_ID, UserRole.ORG_ADMIN)],
        });

        toggle(BETA_ID);
        pickBulkRole('Editor');
        toggle(BETA_ID);

        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: UserRole.VIEWER },
            { orgId: BETA_ID, roleId: UserRole.ORG_ADMIN },
        ]);
    });

    it('locks the bulk role and the selection, keeping existing memberships, when the step is disabled', () => {
        render({ isEditMode: true, memberships: [membership(ALPHA_ID, UserRole.VIEWER)], disabled: true });

        expect(bulkRoleTrigger().disabled).toBe(true);

        toggleAll();

        expect(assignments()).toEqual([{ orgId: ALPHA_ID, roleId: UserRole.VIEWER }]);
    });

    it('adds an unselected org to the selection when a role is picked on its row', () => {
        render({ isEditMode: true, memberships: [membership(ALPHA_ID, UserRole.VIEWER)] });

        pickRowRole(BETA_ID, 'Beta reviewer');

        expect(checkbox(BETA_ID).checked).toBe(true);
        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: UserRole.VIEWER },
            { orgId: BETA_ID, roleId: BETA_CUSTOM_ROLE_ID },
        ]);
    });

    it('keeps orgs hidden by the search selected, with their roles', () => {
        render({
            isEditMode: true,
            memberships: [membership(ALPHA_ID, UserRole.VIEWER), membership(BETA_ID, UserRole.ORG_ADMIN)],
        });

        search('beta');
        expect(shownOrganizations()).toEqual(['Beta']);
        // "Deselect all" during the search clears only the shown Beta; ticked again, it keeps its role.
        toggleAll();
        toggle(BETA_ID);
        search('');

        expect(assignments()).toEqual([
            { orgId: ALPHA_ID, roleId: UserRole.VIEWER },
            { orgId: BETA_ID, roleId: UserRole.ORG_ADMIN },
        ]);
    });
});
