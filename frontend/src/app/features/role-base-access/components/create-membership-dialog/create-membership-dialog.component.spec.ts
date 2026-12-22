import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { ActionCode, FullMembership, Organization, ResourceCode, UserRole } from '@shared/models';
import { of, Subject } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ProfileService } from '../../../../services/auth/profile.service';
import { memberOf } from '../../../../services/auth/testing/current-user-fixtures';
import { ConfigService } from '../../../../services/config';
import { ToastService } from '../../../../services/notifications';
import { AggregatedUser } from '../../models/aggregated-user.model';
import { RolesService } from '../../services/admin/roles.service';
import { CreateMembershipDialogComponent } from './create-membership-dialog.component';

const MEMBERSHIPS_URL = '/api/admin/memberships/';
const ALPHA: Organization = { id: 10, name: 'Alpha' };
const BETA: Organization = { id: 20, name: 'Beta' };
/** The admin is a member here but may only read memberships. */
const READ_ONLY: Organization = { id: 30, name: 'Read only' };
/** The admin is not a member here at all. */
const OUTSIDE: Organization = { id: 40, name: 'Outside' };
const MEMBERSHIPS_UPDATABLE_IN = new Set([ALPHA.id, BETA.id]);

// jsdom has no ResizeObserver; the overflow directives in the dialog's templates only need it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

function membership(id: number, organization: Organization): FullMembership {
    return { id, organization, role: { id: UserRole.MEMBER, name: 'Member' }, joined_at: '2026-01-01T00:00:00Z' };
}

const EDITED_USER: AggregatedUser = {
    id: 5,
    email: 'user5@example.com',
    displayName: 'User 5',
    avatarUrl: null,
    isSuperadmin: false,
    isActive: true,
    lastLogin: null,
    memberships: [membership(101, ALPHA), membership(102, BETA), membership(103, READ_ONLY), membership(104, OUTSIDE)],
};

describe('CreateMembershipDialogComponent editing a user', () => {
    let http: HttpTestingController;
    let fixture: ComponentFixture<CreateMembershipDialogComponent>;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        TestBed.configureTestingModule({
            providers: [
                provideHttpClient(),
                provideHttpClientTesting(),
                { provide: ConfigService, useValue: { apiUrl: '/api/' } as unknown as ConfigService },
                {
                    provide: DialogRef,
                    useValue: {
                        close: vi.fn(),
                        keydownEvents: new Subject<KeyboardEvent>(),
                        backdropClick: new Subject<MouseEvent>(),
                    },
                },
                { provide: DIALOG_DATA, useValue: { user: EDITED_USER } },
                { provide: ToastService, useValue: { success: vi.fn(), error: vi.fn() } },
                {
                    provide: ProfileService,
                    useValue: { currentUserSignal: signal(memberOf(ALPHA, BETA, READ_ONLY)) },
                },
                {
                    provide: PermissionsService,
                    useValue: {
                        canInOrg: (orgId: number, resource: ResourceCode, action: ActionCode) =>
                            resource !== ResourceCode.Memberships ||
                            action === ActionCode.Read ||
                            MEMBERSHIPS_UPDATABLE_IN.has(orgId),
                    },
                },
                {
                    provide: RolesService,
                    useValue: {
                        loadAssignableRoles: () =>
                            of({ built_in_roles: [], results: [], count: 0, next: null, previous: null }),
                    },
                },
            ],
        });
        http = TestBed.inject(HttpTestingController);
        fixture = TestBed.createComponent(CreateMembershipDialogComponent);
        fixture.detectChanges();
        fixture.detectChanges();
    });

    afterEach(() => {
        http.verify();
        vi.unstubAllGlobals();
    });

    function host(): HTMLElement {
        return fixture.nativeElement as HTMLElement;
    }

    function untick(organization: Organization): void {
        const row = [...host().querySelectorAll('.table-row')].find(
            (candidate) => candidate.querySelector('.org-name')?.textContent?.trim() === organization.name
        )!;
        row.querySelector<HTMLInputElement>('app-checkbox input')!.click();
        fixture.detectChanges();
    }

    function save(): void {
        [...host().querySelectorAll<HTMLButtonElement>('header app-button button')]
            .find((button) => button.textContent?.trim() === 'Save')!
            .click();
    }

    it('removes only the unticked membership, not the ones in organizations it does not list', () => {
        expect([...host().querySelectorAll('.table-row .org-name')].map((name) => name.textContent?.trim())).toEqual([
            'Alpha',
            'Beta',
        ]);

        untick(ALPHA);
        save();

        const removal = http.expectOne(`${MEMBERSHIPS_URL}101/`);
        expect(removal.request.method).toBe('DELETE');
        removal.flush(null);
    });
});
