import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ConfirmationDialogService } from '@shared/components';
import { GetOrganizationResponse, GetRoleResponse, Organization, UserRole } from '@shared/models';
import { of } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { createFakeDialogRef, FakeDialogRef } from '../../../../shared/components/dialog-shell/testing/fake-dialog-ref';
import { AggregatedUser } from '../../models/aggregated-user.model';
import { RolesService } from '../../services/admin/roles.service';
import { CreateUserDialogComponent } from './create-user-dialog.component';

const ORGANIZATIONS_URL = '/api/admin/organizations/';
const ALPHA: Organization = { id: 10, name: 'Alpha' };
const BETA: Organization = { id: 20, name: 'Beta' };

// jsdom has no ResizeObserver; the overflow directives in the dialog's templates only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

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

function listed(organization: Organization): GetOrganizationResponse {
    return {
        ...organization,
        is_active: true,
        member_count: 1,
        admins: [],
        created_at: '2026-01-01T00:00:00Z',
        updated_at: '2026-01-01T00:00:00Z',
    };
}

const EDITED_USER: AggregatedUser = {
    id: 5,
    email: 'user5@example.com',
    displayName: 'User 5',
    avatarUrl: null,
    isSuperadmin: false,
    isActive: true,
    lastLogin: null,
    memberships: [
        {
            id: 100,
            organization: ALPHA,
            role: { id: UserRole.MEMBER, name: 'Member' },
            joined_at: '2026-01-01T00:00:00Z',
        },
    ],
};

describe('CreateUserDialogComponent', () => {
    let http: HttpTestingController;
    let fixture: ComponentFixture<CreateUserDialogComponent>;
    let dialogRef: FakeDialogRef;

    function render(user?: AggregatedUser): void {
        dialogRef = createFakeDialogRef();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: DialogRef,
                    useValue: dialogRef,
                },
                { provide: DIALOG_DATA, useValue: { user } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                { provide: ConfirmationDialogService, useValue: {} },
                { provide: PermissionsService, useValue: { canInOrg: () => true } },
                {
                    provide: RolesService,
                    useValue: {
                        loadAssignableRoles: () =>
                            of({
                                built_in_roles: [role(UserRole.MEMBER, 'Member')],
                                results: [],
                                count: 0,
                                next: null,
                                previous: null,
                            }),
                    },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateUserDialogComponent);
        fixture.detectChanges();
    }

    /** Answers the organization list one page per entry of `pages`, each but the last pointing to the next. */
    function answerOrganizations(...pages: Organization[][]): void {
        pages.forEach((organizations, index) => {
            const isLastPage = index === pages.length - 1;
            http.expectOne(
                (request) => request.url === ORGANIZATIONS_URL && request.params.get('page') === String(index + 1)
            ).flush({
                count: pages.flat().length,
                next: isLastPage ? null : `${ORGANIZATIONS_URL}?page=${index + 2}`,
                previous: null,
                results: organizations.map(listed),
            });
        });
        fixture.detectChanges();
        fixture.detectChanges();
    }

    function failOrganizations(): void {
        http.expectOne((request) => request.url === ORGANIZATIONS_URL).flush('Server error', {
            status: 500,
            statusText: 'Internal Server Error',
        });
        fixture.detectChanges();
    }

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function shownOrganizations(): string[] {
        return [...host().querySelectorAll('.table-row .org-name')].map((name) => name.textContent?.trim() ?? '');
    }

    function buttonLabelled(label: string): HTMLButtonElement {
        return [...host().querySelectorAll<HTMLButtonElement>('button')].find(
            (button) => button.textContent?.trim() === label
        )!;
    }

    const saveButton = (): HTMLButtonElement => buttonLabelled('Save');

    function pressEnter(): void {
        const event = new KeyboardEvent('keydown', { key: 'Enter', bubbles: true, cancelable: true });
        host().dispatchEvent(event);
        dialogRef.keydownEvents.next(event);
    }

    function toggleOrg(organization: Organization): void {
        [...host().querySelectorAll('.table-row')]
            .find((row) => row.querySelector('.org-name')?.textContent?.trim() === organization.name)!
            .querySelector<HTMLInputElement>('.table-cell.checkbox input[type="checkbox"]')!
            .click();
        fixture.detectChanges();
    }

    function pickBulkRole(name: string): void {
        host().querySelector<HTMLButtonElement>('.bulk-role-select .selector__btn')!.click();
        fixture.detectChanges();
        [...document.querySelectorAll<HTMLElement>('.selector__option')]
            .find((option) => option.querySelector('.selector__text')?.textContent?.trim() === name)!
            .click();
        fixture.detectChanges();
    }

    function toggleSuperadmin(): void {
        host().querySelector<HTMLInputElement>('input[aria-label="Make Superadmin"]')!.click();
        fixture.detectChanges();
    }

    function type(selector: string, value: string): void {
        const input = host().querySelector<HTMLInputElement>(selector)!;
        input.value = value;
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
    }

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    it('blocks Save while a selected organization has no role, then adds the membership with the picked role', () => {
        render(EDITED_USER);
        answerOrganizations([ALPHA, BETA]);
        expect(saveButton().disabled).toBe(false);

        toggleOrg(BETA);
        expect(saveButton().disabled).toBe(true);

        pickBulkRole('Editor');
        expect(saveButton().disabled).toBe(false);
        saveButton().click();

        const addition = http.expectOne('/api/admin/memberships/');
        expect(addition.request.method).toBe('POST');
        expect(addition.request.body).toEqual({ org_id: BETA.id, user_id: 5, role_id: UserRole.MEMBER });
        addition.flush({});
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('does not block a superadmin, whose organization assignments are skipped', () => {
        render(EDITED_USER);
        answerOrganizations([ALPHA, BETA]);
        toggleOrg(BETA);
        expect(saveButton().disabled).toBe(true);

        toggleSuperadmin();

        expect(saveButton().disabled).toBe(false);
    });

    it('lists the organizations of every page', () => {
        render(EDITED_USER);

        answerOrganizations([ALPHA], [BETA]);

        expect(shownOrganizations()).toEqual(['Alpha', 'Beta']);
    });

    it('removes the membership of an organization unticked in the table', () => {
        render(EDITED_USER);
        answerOrganizations([ALPHA, BETA]);

        toggleOrg(ALPHA);
        saveButton().click();

        const removal = http.expectOne('/api/admin/memberships/100/');
        expect(removal.request.method).toBe('DELETE');
        removal.flush(null);
    });

    it('saves nothing, by click or Enter, when the organizations fail to load', () => {
        render(EDITED_USER);

        failOrganizations();
        saveButton().click();
        pressEnter();

        expect(saveButton().disabled).toBe(true);
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
        http.expectNone(() => true);
    });

    it('creates a superadmin, but not a regular user, when the organizations fail to load', () => {
        render();
        failOrganizations();
        type('input#user-details-email', 'new@example.com');
        type('input#user-details-password', 'secret-password');
        expect(buttonLabelled('Create').disabled).toBe(true);

        toggleSuperadmin();
        buttonLabelled('Create').click();

        const creation = http.expectOne('/api/admin/users/');
        expect(creation.request.method).toBe('POST');
        expect(creation.request.body).toEqual({ email: 'new@example.com', password: 'secret-password' });
        creation.flush({ id: 7, email: 'new@example.com' });
        http.expectOne('/api/admin/users/7/grant-superadmin/').flush(null);
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });
});
