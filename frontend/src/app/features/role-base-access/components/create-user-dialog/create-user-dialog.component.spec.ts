import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { AppTableComponent, ConfirmationDialogService } from '@shared/components';
import { GetOrganizationResponse, GetRoleResponse, Organization, UserRole } from '@shared/models';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { AggregatedUser } from '../../models/aggregated-user.model';
import { RolesService } from '../../services/admin/roles.service';
import { CreateUserDialogComponent } from './create-user-dialog.component';
import { StepAssignToOrgComponent } from './steps/assign-to-org/step-assign-to-org.component';
import { StepUserDetailsComponent } from './steps/user-details/step-user-details.component';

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
    let dialogKeys: Subject<KeyboardEvent>;

    function render(user?: AggregatedUser): void {
        dialogKeys = new Subject<KeyboardEvent>();
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                { provide: DialogRef, useValue: { close: vi.fn(), keydownEvents: dialogKeys } },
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
        dialogKeys.next(event);
    }

    const step = (): StepAssignToOrgComponent =>
        fixture.debugElement.query(By.directive(StepAssignToOrgComponent))
            .componentInstance as StepAssignToOrgComponent;
    const details = (): StepUserDetailsComponent =>
        fixture.debugElement.query(By.directive(StepUserDetailsComponent))
            .componentInstance as StepUserDetailsComponent;
    const toggleOrg = (organization: Organization): void => {
        const table = fixture.debugElement.query(By.directive(AppTableComponent))
            .componentInstance as AppTableComponent;
        table.toggleRow(
            step()
                .organizationsTableData()
                .find((row) => row['id'] === organization.id)!
        );
        fixture.detectChanges();
    };

    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    it('blocks Save while a selected organization has no role', () => {
        render(EDITED_USER);
        answerOrganizations([ALPHA, BETA]);
        expect(fixture.componentInstance.submitDisabled()).toBe(false);

        toggleOrg(BETA);
        expect(fixture.componentInstance.submitDisabled()).toBe(true);

        step().onBulkRoleSelected(UserRole.MEMBER);
        fixture.detectChanges();
        expect(fixture.componentInstance.submitDisabled()).toBe(false);
        expect(step().getAssignments()).toEqual([
            { orgId: ALPHA.id, roleId: UserRole.MEMBER },
            { orgId: BETA.id, roleId: UserRole.MEMBER },
        ]);
    });

    it('does not block a superadmin, whose organization assignments are skipped', () => {
        render(EDITED_USER);
        answerOrganizations([ALPHA, BETA]);
        toggleOrg(BETA);
        expect(fixture.componentInstance.submitDisabled()).toBe(true);

        details().form.controls.superadmin.setValue(true);
        fixture.detectChanges();

        expect(fixture.componentInstance.submitDisabled()).toBe(false);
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

    it('shows an error instead of the table and saves nothing when the organizations fail to load', () => {
        render(EDITED_USER);

        failOrganizations();
        saveButton().click();
        pressEnter();
        fixture.componentInstance.onSubmit();

        expect(host().querySelector('app-error-banner')?.textContent).toContain("Couldn't load the organizations");
        expect(host().querySelector('app-table')).toBeNull();
        expect(saveButton().disabled).toBe(true);
        expect(TestBed.inject(DialogRef).close).not.toHaveBeenCalled();
        http.expectNone(() => true);
    });

    it('shows the table after a retry of a failed organization load', () => {
        render(EDITED_USER);
        failOrganizations();

        buttonLabelled('Retry').click();
        fixture.detectChanges();
        expect(host().querySelector('app-loading-spinner')).not.toBeNull();
        expect(buttonLabelled('Retry')).toBeUndefined();

        answerOrganizations([ALPHA, BETA]);

        expect(host().querySelector('app-error-banner')).toBeNull();
        expect(shownOrganizations()).toEqual(['Alpha', 'Beta']);
        expect(saveButton().disabled).toBe(false);
    });

    it('lets a superadmin be granted, but not a regular save, when the organizations fail to load', () => {
        render({ ...EDITED_USER, memberships: [] });
        failOrganizations();

        details().form.controls.superadmin.setValue(true);
        fixture.detectChanges();
        expect(saveButton().disabled).toBe(false);

        details().form.controls.superadmin.setValue(false);
        fixture.detectChanges();
        expect(saveButton().disabled).toBe(true);

        details().form.controls.superadmin.setValue(true);
        fixture.detectChanges();
        saveButton().click();

        http.expectOne('/api/admin/users/5/grant-superadmin/').flush(null);
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });

    it('creates a superadmin, but not a regular user, when the organizations fail to load', () => {
        render();
        failOrganizations();
        details().form.patchValue({ email: 'new@example.com', password: 'secret-password' });
        fixture.detectChanges();
        expect(buttonLabelled('Create').disabled).toBe(true);

        details().form.controls.superadmin.setValue(true);
        fixture.detectChanges();
        buttonLabelled('Create').click();

        const creation = http.expectOne('/api/admin/users/');
        expect(creation.request.method).toBe('POST');
        creation.flush({ id: 7, email: 'new@example.com' });
        http.expectOne('/api/admin/users/7/grant-superadmin/').flush(null);
        expect(TestBed.inject(DialogRef).close).toHaveBeenCalledWith(true);
    });
});
