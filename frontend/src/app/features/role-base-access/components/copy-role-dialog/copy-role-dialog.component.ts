import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { HttpErrorResponse } from '@angular/common/http';
import { ChangeDetectionStrategy, Component, computed, DestroyRef, inject, signal } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { FormControl, FormGroup, ReactiveFormsModule, Validators } from '@angular/forms';
import { MatTooltip } from '@angular/material/tooltip';
import {
    AppSvgIconComponent,
    ButtonComponent,
    CustomInputComponent,
    HelpTooltipComponent,
    SelectComponent,
    SelectItem,
    ValidationErrorsComponent,
} from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';
import { ActionCode, DuplicateRoleResponse, GetRoleResponse, ResourceCode } from '@shared/models';
import { formatDeniedEntitiesMessage, roleDisplayName } from '@shared/utils';
import { filter, finalize } from 'rxjs';

import { PermissionsService } from '../../../../services/auth/permissions.service';
import { ToastService } from '../../../../services/notifications';
import { OrganizationsStorageService } from '../../services/admin/organizations-storage.service';
import { RolesService } from '../../services/admin/roles.service';

const COPY_SUFFIX = ' (Copy)';
/** The longest role name (the form's `maxLength`). */
const NAME_MAX_LENGTH = 50;

export interface CopyRoleDialogData {
    source: GetRoleResponse;
}

@Component({
    selector: 'app-copy-role-dialog',
    templateUrl: './copy-role-dialog.component.html',
    styleUrls: ['./copy-role-dialog.component.scss'],
    changeDetection: ChangeDetectionStrategy.OnPush,
    imports: [
        AppSvgIconComponent,
        ButtonComponent,
        CustomInputComponent,
        EnterSubmitDirective,
        HelpTooltipComponent,
        ReactiveFormsModule,
        SelectComponent,
        ValidationErrorsComponent,
        MatTooltip,
    ],
})
export class CopyRoleDialogComponent {
    private dialogRef = inject<DialogRef<DuplicateRoleResponse>>(DialogRef);
    private data = inject<CopyRoleDialogData>(DIALOG_DATA);
    private permissionsService = inject(PermissionsService);
    private rolesService = inject(RolesService);
    private orgStorage = inject(OrganizationsStorageService);
    private toast = inject(ToastService);
    private destroyRef = inject(DestroyRef);

    readonly source = this.data.source;

    readonly form = new FormGroup({
        // Every Duplicate (roles list, role view, editor) opens here, so this is the one place the name is proposed.
        name: new FormControl(copyName(roleDisplayName(this.source.name)), {
            nonNullable: true,
            validators: [Validators.required, Validators.minLength(3), Validators.maxLength(NAME_MAX_LENGTH)],
        }),
    });

    readonly targetOrgId = signal<number | null>(null);
    readonly orgOptions = signal<SelectItem<number>[]>([]);
    readonly isSubmitting = signal(false);

    readonly canSubmit = computed(() => !this.isSubmitting() && this.targetOrgId() !== null);

    /** A copy into another organization gets the Default Actions only; a built-in role has no rules on items. */
    readonly rulesStayBehind = computed(() => {
        const orgId = this.targetOrgId();
        return !this.source.is_built_in && orgId !== null && orgId !== this.source.org_id;
    });

    constructor() {
        this.loadCreatableOrgs();
        // disableClose keeps a stray backdrop click from losing the form; Escape is asked for, so it cancels.
        // A dropdown that closed on this Escape has taken it.
        this.dialogRef.keydownEvents
            .pipe(
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((event) => {
                event.preventDefault();
                this.onCancel();
            });
    }

    private loadCreatableOrgs(): void {
        if (this.permissionsService.isSuperadmin) {
            this.orgStorage
                .getOrganizations()
                .pipe(takeUntilDestroyed(this.destroyRef))
                .subscribe((orgs) => {
                    const options = orgs.filter((o) => o.is_active).map((o) => ({ name: o.name, value: o.id }));
                    this.orgOptions.set(options);
                    this.preselectTargetOrg(options);
                });
            return;
        }

        const creatable = this.permissionsService.orgsWith(ResourceCode.Roles, ActionCode.Create);
        const options: SelectItem<number>[] = creatable.map((o) => ({ name: o.name, value: o.id }));
        this.orgOptions.set(options);
        this.preselectTargetOrg(options);
    }

    /** Prefer the source role's own org as the default target when available; otherwise auto-pick if only one option. */
    private preselectTargetOrg(options: SelectItem<number>[]): void {
        if (this.targetOrgId() !== null) return;
        const sourceOrgId = this.source.org_id;
        if (sourceOrgId !== null && options.some((o) => o.value === sourceOrgId)) {
            this.targetOrgId.set(sourceOrgId);
            return;
        }
        if (options.length === 1) this.targetOrgId.set(options[0].value);
    }

    onTargetOrgChanged(value: unknown): void {
        this.targetOrgId.set(typeof value === 'number' ? value : null);
    }

    onCopy(): void {
        if (!this.canSubmit()) {
            this.form.markAllAsTouched();
            return;
        }
        const name = this.form.controls.name.value.trim();
        const orgId = this.targetOrgId()!;

        this.isSubmitting.set(true);
        // The backend copies the role as stored, with the rules on items it may copy (also ones the admin can't see).
        this.rolesService
            .duplicateRole(this.source.id, { name, description: this.source.description, org_id: orgId })
            .pipe(
                finalize(() => this.isSubmitting.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe({
                next: (copy) => {
                    const rulesLeft = !copy.entity_permissions_copied && !this.source.is_built_in;
                    this.toast.success(
                        rulesLeft
                            ? 'Role duplicated. Per-item rules were not copied to another organization.'
                            : 'Role duplicated'
                    );
                    this.dialogRef.close(copy);
                },
                error: (err: HttpErrorResponse) => this.handleError(err),
            });
    }

    private handleError(err: HttpErrorResponse): void {
        const code: string | undefined = err.error?.code;
        if (code === 'permission_escalation_denied') {
            this.toast.error(
                formatDeniedEntitiesMessage(
                    err.error,
                    "You can't duplicate this role — it grants permissions you don't have in the target organization."
                )
            );
            return;
        }
        this.toast.error(err.error?.message ?? 'Failed to duplicate role');
    }

    onCancel(): void {
        this.dialogRef.close();
    }
}

/** `<name> (Copy)`, the name shortened with an ellipsis so the whole stays within the role name limit. */
function copyName(name: string): string {
    const room = NAME_MAX_LENGTH - COPY_SUFFIX.length;
    const base = name.length > room ? `${name.slice(0, room - 1)}…` : name;
    return `${base}${COPY_SUFFIX}`;
}
