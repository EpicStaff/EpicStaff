import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { map, Observable } from 'rxjs';

import { dialogShellConfig } from '../dialog-shell/dialog-shell.config';
import {
    UnsavedChangesDialogComponent,
    UnsavedChangesDialogData,
    UnsavedChangesDialogResult,
} from './unsaved-changes-dialog.component';

export type UnsavedChangesResult = 'save' | 'dont-save' | 'cancel' | 'close';

export const UNSAVED_CHANGES_RESULT = {
    save: 'save',
    dontSave: 'dont-save',
    cancel: 'cancel',
    close: 'close',
} as const satisfies Record<string, UnsavedChangesResult>;

@Injectable({
    providedIn: 'root',
})
export class UnsavedChangesDialogService {
    private readonly dialog = inject(Dialog);

    confirm(options: UnsavedChangesDialogData): Observable<UnsavedChangesResult> {
        const dialogRef = this.dialog.open<UnsavedChangesDialogResult>(
            UnsavedChangesDialogComponent,
            dialogShellConfig({ data: options })
        );

        // The shell's ×, Escape and a backdrop click close without a result: the user closed the dialog.
        return dialogRef.closed.pipe(
            map((result) => {
                if (!result) return 'close';
                return result;
            })
        );
    }

    confirmUnsavedFlowChanges(onSave?: () => Observable<boolean>): Observable<UnsavedChangesResult> {
        return this.confirm({
            title: 'Unsaved Changes',
            message: 'You have unsaved changes in your flow. What would you like to do?',
            saveText: 'Save & Leave',
            dontSaveText: "Don't Save & Leave",
            cancelText: 'Cancel',
            type: 'warning',
            onSave,
        });
    }
}
