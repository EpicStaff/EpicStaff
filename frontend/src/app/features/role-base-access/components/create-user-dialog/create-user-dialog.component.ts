import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { HttpErrorResponse } from '@angular/common/http';
import {
    ChangeDetectionStrategy,
    Component,
    computed,
    DestroyRef,
    inject,
    OnInit,
    signal,
    viewChild,
} from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import {
    ButtonComponent,
    ConfirmationDialogService,
    ErrorBannerComponent,
    LoadingSpinnerComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { FullMembership, Organization } from '@shared/models';
import { escapeHtml, roleDisplayName } from '@shared/utils';
import { catchError, concat, filter, map, Observable, of, switchMap, toArray } from 'rxjs';
import { finalize } from 'rxjs/operators';

import { ToastService } from '../../../../services/notifications';
import { AggregatedUser } from '../../models/aggregated-user.model';
import { OrgAssignment } from '../../models/org-assignment.model';
import { AdminUserService } from '../../services/admin/admin-user.service';
import { MembershipsService } from '../../services/admin/memberships.service';
import { AdminOrganizationsService } from '../../services/admin/organizations.service';
import { diffMemberships, rbacErrorMessage } from '../../utils';
import { StepAssignToOrgComponent } from './steps/assign-to-org/step-assign-to-org.component';
import { StepUserDetailsComponent } from './steps/user-details/step-user-details.component';

export interface UserDialogData {
    user?: AggregatedUser;
}

type OrganizationsLoadState = 'loading' | 'loaded' | 'failed';

@Component({
    selector: 'app-create-user-dialog',
    templateUrl: './create-user-dialog.component.html',
    styleUrls: ['./create-user-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        ButtonComponent,
        EnterSubmitDirective,
        ErrorBannerComponent,
        LoadingSpinnerComponent,
        StepAssignToOrgComponent,
        StepUserDetailsComponent,
    ],
})
export class CreateUserDialogComponent implements OnInit {
    private destroyRef = inject(DestroyRef);
    private dialogRef = inject(DialogRef);
    private dialogData = inject<UserDialogData>(DIALOG_DATA, { optional: true });
    private adminUserService = inject(AdminUserService);
    private membershipsService = inject(MembershipsService);
    private organizationsApi = inject(AdminOrganizationsService);
    private toast = inject(ToastService);
    private confirmation = inject(ConfirmationDialogService);

    private userDetailsStep = viewChild(StepUserDetailsComponent);
    private assignToOrgStep = viewChild(StepAssignToOrgComponent);

    editUser = signal<AggregatedUser | null>(this.dialogData?.user ?? null);
    availableOrganizations = signal<Organization[]>([]);
    isSubmitting = signal<boolean>(false);
    organizationsLoadState = signal<OrganizationsLoadState>('loading');

    editMode = computed(() => this.editUser() !== null);
    existingMemberships = computed<FullMembership[]>(() => this.editUser()?.memberships ?? []);
    superadminActive = computed(() => this.userDetailsStep()?.superadminValue() ?? false);
    // A selected org without a role would be silently dropped by `getAssignments()`. Superadmins skip
    // org assignments entirely (and the step is disabled), so a role-less row cannot block them.
    private hasRoleLessOrg = computed(
        () => !this.superadminActive() && (this.assignToOrgStep()?.hasInvalidRow() ?? false)
    );
    hasInvalidInput = computed(() => !(this.userDetailsStep()?.isFormValid() ?? false) || this.hasRoleLessOrg());
    // The membership diff needs the full organization list; a superadmin save changes no memberships.
    private organizationsMissing = computed(
        () => !this.superadminActive() && this.organizationsLoadState() !== 'loaded'
    );
    saveBlocked = computed(() => this.hasInvalidInput() || this.organizationsMissing());
    submitDisabled = computed(() => this.isSubmitting() || this.saveBlocked());

    ngOnInit(): void {
        // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
        // A dropdown that closed on this Escape has taken it.
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) => {
                event.preventDefault();
                this.onClose();
            });
        this.loadOrganizations();
    }

    onClose(): void {
        this.dialogRef.close();
    }

    protected retryLoadOrganizations(): void {
        if (this.organizationsLoadState() === 'loading') return;
        this.organizationsLoadState.set('loading');
        this.loadOrganizations();
    }

    onSubmit(): void {
        const detailsStep = this.userDetailsStep();
        if (!detailsStep || !detailsStep.isFormValid() || this.organizationsMissing()) return;

        this.isSubmitting.set(true);

        const { email, password, superadmin } = detailsStep.form.getRawValue();
        const assignments = this.assignToOrgStep()?.getAssignments() ?? [];

        this.performSubmit(email!, password!, superadmin ?? false, assignments)
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.isSubmitting.set(false))
            )
            .subscribe({
                next: (success) => {
                    if (!success) return;
                    this.toast.success(this.editMode() ? 'User updated successfully.' : 'User created successfully.');
                    this.dialogRef.close(true);
                },
                error: (err: HttpErrorResponse) => this.toast.error(rbacErrorMessage(err, 'Operation failed.')),
            });
    }

    private performSubmit(
        email: string,
        password: string,
        superadmin: boolean,
        assignments: OrgAssignment[]
    ): Observable<boolean> {
        if (this.editMode()) {
            const user = this.editUser()!;
            const grantingSuperadmin = superadmin && !user.isSuperadmin && user.memberships.length > 0;
            if (grantingSuperadmin) {
                return this.confirmGrantSuperadmin(user).pipe(
                    switchMap((confirmed) =>
                        confirmed ? this.updateExistingUser(user, assignments, superadmin) : of(false)
                    )
                );
            }
            return this.updateExistingUser(user, assignments, superadmin);
        }
        return this.createUserAsSuperadmin(email, password, superadmin, assignments);
    }

    private confirmGrantSuperadmin(user: AggregatedUser): Observable<boolean> {
        const label = escapeHtml(user.displayName || user.email);
        const rolesList = user.memberships
            .map(
                (m) =>
                    `<strong>${escapeHtml(roleDisplayName(m.role.name))}</strong> in <strong>${escapeHtml(m.organization.name)}</strong>`
            )
            .join(', ');
        return this.confirmation
            .confirm({
                title: `Make ${label} a superadmin?`,
                message: `${label} will lose ${rolesList}. Revoking superadmin later will not restore them. Superadmins reach every organization already.`,
                confirmText: 'Grant superadmin',
                cancelText: 'Cancel',
                type: 'danger',
            })
            .pipe(map((result) => result === true));
    }

    private createUserAsSuperadmin(
        email: string,
        password: string,
        superadmin: boolean,
        assignments: OrgAssignment[]
    ): Observable<boolean> {
        return this.adminUserService.createUser({ email, password }).pipe(
            switchMap((user) => {
                // Superadmins have implicit access to every org — skip membership creation entirely.
                if (superadmin) {
                    return this.adminUserService.grantSuperadmin(user.id).pipe(map(() => true));
                }
                return this.createMembershipsForUser(user.id, assignments).pipe(map(() => true));
            })
        );
    }

    private createMembershipsForUser(userId: number, assignments: OrgAssignment[]): Observable<unknown> {
        if (!assignments.length) return of(null);
        const orgNameById = new Map(this.availableOrganizations().map((o) => [o.id, o.name]));
        const ops = assignments.map((a) =>
            this.membershipsService.create({ org_id: a.orgId, user_id: userId, role_id: a.roleId }).pipe(
                map(() => true),
                catchError((err: HttpErrorResponse) => {
                    const orgName = orgNameById.get(a.orgId) ?? `organization #${a.orgId}`;
                    this.toast.error(rbacErrorMessage(err, `Failed to add user to ${orgName}.`));
                    return of(false);
                })
            )
        );
        return concat(...ops).pipe(toArray());
    }

    /** Edit flow: diff `assignments` vs existing memberships and superadmin flag.
     *   - Granting superadmin → grant only; backend wipes memberships, so any local diff is discarded.
     *   - Revoking superadmin → revoke first, then run the membership diff (backend rejects membership
     *     writes while the user is still superadmin).
     *   - No superadmin change → run the membership diff in parallel. */
    private updateExistingUser(
        user: AggregatedUser,
        assignments: OrgAssignment[],
        wantsSuperadmin: boolean
    ): Observable<boolean> {
        const granting = wantsSuperadmin && !user.isSuperadmin;
        const revoking = !wantsSuperadmin && user.isSuperadmin;

        if (granting) {
            return this.adminUserService.grantSuperadmin(user.id).pipe(map(() => true));
        }

        if (revoking) {
            return this.adminUserService
                .revokeSuperadmin(user.id)
                .pipe(switchMap(() => this.applyMembershipChanges(user, assignments)));
        }

        return this.applyMembershipChanges(user, assignments);
    }

    private applyMembershipChanges(user: AggregatedUser, assignments: OrgAssignment[]): Observable<boolean> {
        const shownOrgIds = this.assignToOrgStep()?.shownOrgIds() ?? new Set<number>();
        const changes = diffMemberships(user.memberships, assignments, shownOrgIds);
        return this.membershipsService.applyChanges(user.id, changes).pipe(map(() => true));
    }

    /** Every page, not the shared cache (first page only): each of the user's memberships needs its row. */
    private loadOrganizations(): void {
        this.organizationsApi
            .listAll()
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe({
                next: (organizations) => {
                    this.availableOrganizations.set(organizations);
                    this.organizationsLoadState.set('loaded');
                },
                error: () => this.organizationsLoadState.set('failed'),
            });
    }
}
