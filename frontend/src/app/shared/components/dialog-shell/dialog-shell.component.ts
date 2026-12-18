import { DialogRef } from '@angular/cdk/dialog';
import { Component, inject, input } from '@angular/core';

import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { IconButtonComponent } from '../buttons/icon-button/icon-button.component';

/**
 * Frame of a medium (form) or small (confirmation) dialog; open it with `dialogShellConfig()`.
 * Footer buttons go in visual order: `dialogFooter="cancel"` first, the main action last.
 */
@Component({
    selector: 'app-dialog-shell',
    imports: [AppSvgIconComponent, IconButtonComponent],
    templateUrl: './dialog-shell.component.html',
    styleUrls: ['./dialog-shell.component.scss'],
})
export class DialogShellComponent {
    // Not `title`: a static `title` attribute would become the native tooltip of the whole dialog.
    readonly dialogTitle = input.required<string>();
    /** Colored by `--dialog-shell-icon-color`. */
    readonly icon = input<string>();
    readonly closeDisabled = input<boolean>(false);

    // Optional for previews and tests. Declared before `titleId`, which reads it.
    private readonly dialogRef = inject(DialogRef, { optional: true });
    protected readonly titleId = this.dialogRef?.config?.ariaLabelledBy ?? null;

    // No result, like Esc and the backdrop. `disableClose` doesn't cover this button, hence `closeDisabled`.
    close(): void {
        if (!this.dialogRef || this.closeDisabled()) return;
        this.dialogRef.close();
    }
}
