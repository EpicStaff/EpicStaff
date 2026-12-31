import { DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { Component, inject } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';
import { AppSvgIconComponent, ButtonComponent } from '@shared/components';
import { EnterSubmitDirective } from '@shared/directives';

export interface RolePermissionsSaveSummaryDialogData {
    /** What the save changes, one line each, as the backend's dry run says it. */
    lines: string[];
}

/** Shows what saving a role changes before it is saved; closes with `true` to save. */
@Component({
    selector: 'app-role-permissions-save-summary-dialog',
    templateUrl: './role-permissions-save-summary-dialog.component.html',
    styleUrls: ['./role-permissions-save-summary-dialog.component.scss'],
    imports: [AppSvgIconComponent, ButtonComponent, EnterSubmitDirective, MatTooltip],
})
export class RolePermissionsSaveSummaryDialogComponent {
    protected readonly data = inject<RolePermissionsSaveSummaryDialogData>(DIALOG_DATA);

    private readonly dialogRef = inject<DialogRef<boolean>>(DialogRef);

    onSave(): void {
        this.dialogRef.close(true);
    }

    onCancel(): void {
        this.dialogRef.close(false);
    }
}
