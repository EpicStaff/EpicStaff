import { Dialog } from '@angular/cdk/dialog';
import { inject, Injectable } from '@angular/core';
import { map, Observable } from 'rxjs';

import { escapeHtml } from '../../utils/escape-html.util';
import { recycleBinNotice } from '../../utils/recycle-bin-notice.util';
import { dialogShellConfig } from '../dialog-shell/dialog-shell.config';
import { ConfirmationDialogComponent, ConfirmationDialogData, DialogResult } from './confirmation-dialog.component';

export type ConfirmationResult = boolean | 'close';

export interface ConfirmationResultWithOptions {
    confirmed: boolean;
    checked: boolean;
}

@Injectable({
    providedIn: 'root',
})
export class ConfirmationDialogService {
    private readonly dialog = inject(Dialog);

    /** `true` for the main button, `false` for Cancel, `'close'` for the X, Esc or a click on the backdrop. */
    confirm(options: ConfirmationDialogData): Observable<ConfirmationResult> {
        return this.openDialog(options).pipe(
            map((result) => {
                if (!result) return 'close';
                return result.action === 'confirm';
            })
        );
    }

    /** As `confirm`, with the checkbox state; `'close'` for the X, Esc or a click on the backdrop. */
    confirmWithOptions(options: ConfirmationDialogData): Observable<ConfirmationResultWithOptions | 'close'> {
        return this.openDialog(options).pipe(
            map((result) => {
                if (!result) return 'close';
                return {
                    confirmed: result.action === 'confirm',
                    checked: result.checked ?? false,
                };
            })
        );
    }

    // Every confirmation opens with the shared size and surface; callers pass no open config of their own.
    private openDialog(options: ConfirmationDialogData): Observable<DialogResult | undefined> {
        const dialogRef = this.dialog.open<DialogResult>(
            ConfirmationDialogComponent,
            dialogShellConfig({ data: options })
        );
        return dialogRef.closed;
    }

    confirmDelete(itemName: string): Observable<ConfirmationResult> {
        return this.confirm({
            title: 'Confirm Deletion',
            message: `Are you sure you want to delete <strong>${escapeHtml(itemName)}</strong>? <br> This action cannot be undone.`,
            confirmText: 'Delete',
            cancelText: 'Cancel',
            type: 'danger',
        });
    }

    /** Delete confirmation for an item that moves to the recycle bin. Truncates, then escapes, the name. */
    confirmMoveToRecycleBin(
        itemName: string,
        retentionDays: number | null,
        maxLength: number = 50,
        // Plain text for the dialog's caution block: what else the delete changes.
        caution?: string
    ): Observable<ConfirmationResult> {
        // Truncate first: escaping first could cut an entity like &amp; in half.
        const truncatedName = itemName.length > maxLength ? `${itemName.substring(0, maxLength)}...` : itemName;

        return this.confirm({
            title: 'Confirm Deletion',
            message: `Are you sure you want to delete <strong>${escapeHtml(truncatedName)}</strong>? ${recycleBinNotice(retentionDays)}`,
            caution: caution === undefined ? undefined : escapeHtml(caution),
            confirmText: 'Delete',
            cancelText: 'Cancel',
            type: 'danger',
        });
    }
}
