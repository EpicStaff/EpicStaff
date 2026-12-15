import { ConfirmationDialogService } from '@shared/components';
import { filter, map, Observable } from 'rxjs';

/**
 * Asks before a section's "Reset to defaults" clears every setting it holds, as the Shortcuts section does. Emits once,
 * only when the user confirms; `message` says what the section goes back to.
 */
export function confirmResetToDefaults(dialog: ConfirmationDialogService, message: string): Observable<void> {
    return dialog
        .confirm({ title: 'Reset to defaults?', message, confirmText: 'Reset', cancelText: 'Cancel', type: 'warning' })
        .pipe(
            filter((result) => result === true),
            map(() => undefined)
        );
}
