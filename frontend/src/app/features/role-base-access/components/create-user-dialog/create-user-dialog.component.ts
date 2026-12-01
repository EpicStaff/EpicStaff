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
import { ButtonComponent, ConfirmationDialogService, LoadingSpinnerComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { FullMembership, Organization } from '@shared/models';
import { escapeHtml, roleDisplayName } from '@shared/utils';
import { catchError, concat, filter, forkJoin, map, Observable, of, switchMap, toArray } from 'rxjs';
import { finalize } from 'rxjs/operators';

import { ToastService } from '../../../../services/notifications';
import { AggregatedUser } from '../../models/aggregated-user.model';
import { AdminUserService } from '../../services/admin/admin-user.service';
import { MembershipsService } from '../../services/admin/memberships.service';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { rbacErrorMessage } from '../../utils';
import { OrgAssignment, StepAssignToOrgComponent } from './steps/assign-to-org/step-assign-to-org.component';
import { StepUserDetailsComponent } from './steps/user-details/step-user-details.component';

export interface UserDialogData {
    user?: AggregatedUser;
}

@Component({
    selector: 'app-create-user-dialog',
    templateUrl: './create-user-dialog.component.html',
    styleUrls: ['./create-user-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        ButtonComponent,
        EnterSubmitDirective,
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
    private organizationsStorage = inject(OrganizationsStorageService);
    private toast = inject(ToastService);
    private confirmation = inject(ConfirmationDialogService);

    private userDetailsStep = viewChild(StepUserDetailsComponent);
    private assignToOrgStep = viewChild(StepAssignToOrgComponent);

    editUser = signal<AggregatedUser | null>(this.dialogData?.user ?? null);
    availableOrganizations = signal<Organization[]>([]);
    isSubmitting = signal<boolean>(false);
    loadingOrganizations = signal<boolean>(true);

    editMode = computed(() => this.editUser() !== null);
    existingMemberships = computed<FullMembership[]>(() => this.editUser()?.memberships ?? []);
    superadminActive = computed(() => this.userDetailsStep()?.superadminValue() ?? false);
    // A selected org without a role would be silently dropped by `getAssignments()`. Superadmins skip
    // org assignments entirely (and the step is disabled), so a role-less row cannot block them.
    private hasRoleLessOrg = computed(
        () => !this.superadminActive() && (this.assignToOrgStep()?.hasInvalidRow() ?? false)
    );
    hasInvalidInput = computed(() => !(this.userDetailsStep()?.isFormValid() ?? false) || this.hasRoleLessOrg());
    submitDisabled = computed(() => this.isSubmitting() || this.hasInvalidInput());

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

    onSubmit(): void {
        const detailsStep = this.userDetailsStep();
        if (!detailsStep || !detailsStep.isFormValid()) return;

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
                .pipe(switchMap(() => this.runMembershipDiff(user, assignments)));
        }

        return this.runMembershipDiff(user, assignments);
    }

    private runMembershipDiff(user: AggregatedUser, assignments: OrgAssignment[]): Observable<boolean> {
        const membershipByOrg = new Map(user.memberships.map((m) => [m.organization.id, m]));
        const wantedByOrg = new Map(assignments.map((a) => [a.orgId, a.roleId]));

        const ops: Observable<unknown>[] = [];

        for (const a of assignments) {
            const existing = membershipByOrg.get(a.orgId);
            if (!existing) {
                ops.push(this.membershipsService.create({ org_id: a.orgId, user_id: user.id, role_id: a.roleId }));
            } else if (existing.role.id !== a.roleId) {
                ops.push(this.membershipsService.updateRole(existing.id, { role_id: a.roleId }));
            }
        }

        for (const m of user.memberships) {
            if (!wantedByOrg.has(m.organization.id)) {
                ops.push(this.membershipsService.remove(m.id));
            }
        }

        if (!ops.length) return of(true);
        return forkJoin(ops).pipe(map(() => true));
    }

    private loadOrganizations(): void {
        this.organizationsStorage
            .getOrganizations()
            .pipe(
                takeUntilDestroyed(this.destroyRef),
                finalize(() => this.loadingOrganizations.set(false)),
                catchError(() => of([] as Organization[]))
            )
            .subscribe((orgs) => this.availableOrganizations.set(orgs));
    }
}
