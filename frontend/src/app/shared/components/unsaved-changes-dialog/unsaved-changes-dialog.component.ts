import { DIALOG_DATA, DialogModule, DialogRef } from '@angular/cdk/dialog';
import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { EnterSubmitDirective } from '@shared/directives';
import { Observable, of } from 'rxjs';
import { catchError, finalize } from 'rxjs/operators';

import { ButtonComponent } from '../buttons/button/button.component';
import { DialogShellComponent } from '../dialog-shell/dialog-shell.component';
import { Spinner2Component } from '../spinner-type2/spinner.component';

export type UnsavedChangesDialogResult = 'save' | 'dont-save' | 'cancel' | 'close';

export interface UnsavedChangesDialogData {
    title: string;
    message: string;
    saveText?: string;
    dontSaveText?: string;
    cancelText?: string;
    type?: 'warning' | 'danger' | 'info';
    showDontSave?: boolean;
    /** False hides Save, and Enter then does nothing: for a change that cannot be saved from the dialog. */
    showSave?: boolean;
    appearance?: 'default' | 'neutral';
    onSave?: () => Observable<boolean>;
}

@Component({
    selector: 'app-unsaved-changes-dialog',
    imports: [DialogModule, DialogShellComponent, ButtonComponent, Spinner2Component, EnterSubmitDirective],
    templateUrl: './unsaved-changes-dialog.component.html',
    changeDetection: ChangeDetectionStrategy.Eager,
    styleUrls: ['./unsaved-changes-dialog.component.scss'],
})
export class UnsavedChangesDialogComponent {
    public isSaving = false;

    // `data` must stay above the fields below: they read it in their initializers.
    public readonly dialogRef = inject<DialogRef<UnsavedChangesDialogResult>>(DialogRef);
    public readonly data = inject<UnsavedChangesDialogData>(DIALOG_DATA);
    protected readonly type = this.data.type ?? 'warning';
    protected readonly isNeutral = this.data.appearance === 'neutral';
    /** Save is red for a destructive change, purple otherwise; Cancel is a grey outline next to red. */
    protected readonly saveButtonType: ButtonComponent['type'] = this.type === 'danger' ? 'danger' : 'primary';
    protected readonly cancelButtonType: ButtonComponent['type'] =
        this.type === 'danger' ? 'outline-secondary' : 'outline-primary';

    onCancel(): void {
        this.dialogRef.close('cancel');
    }

    onDontSave(): void {
        this.dialogRef.close('dont-save');
    }

    onSave(): void {
        this.isSaving = true;

        if (this.data.onSave) {
            this.data
                .onSave()
                .pipe(
                    catchError(() => of(false)),
                    finalize(() => {
                        this.isSaving = false;
                    })
                )
                .subscribe((success) => {
                    if (success) {
                        this.dialogRef.close('save');
                    }
                });
        } else {
            this.dialogRef.close('save');
        }
    }
}
