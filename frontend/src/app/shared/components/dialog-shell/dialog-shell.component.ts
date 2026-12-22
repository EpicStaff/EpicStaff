import { DialogRef } from '@angular/cdk/dialog';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { Component, effect, inject, input } from '@angular/core';
import { MatTooltip } from '@angular/material/tooltip';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { IconButtonComponent } from '../buttons/icon-button/icon-button.component';

/**
 * Frame of a medium (form) or small (confirmation) dialog; open it with `dialogShellConfig()`.
 * Footer buttons go in visual order: `dialogFooter="cancel"` first, the main action last.
 * More slots: `dialogHeaderActions` (header, between the title and ✕), `dialogBodyHeader` (above the body, stays put
 * while the body scrolls, e.g. tabs) and `dialogFooterStart` (left side of the footer; Cancel then stays on the right).
 * A slot item inside `@if` / `@for` reaches its slot only when it is the block's one root element.
 * A dialog that must not close while it is busy binds `closeDisabled`: it blocks ✕, Esc and the backdrop.
 * `disableClose` from the opener blocks only Esc and the backdrop; ✕ still closes.
 */
@Component({
    selector: 'app-dialog-shell',
    imports: [AppSvgIconComponent, CdkScrollable, IconButtonComponent, MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './dialog-shell.component.html',
    styleUrls: ['./dialog-shell.component.scss'],
})
export class DialogShellComponent {
    // Not `title`: a static `title` attribute would become the native tooltip of the whole dialog.
    readonly dialogTitle = input.required<string>();
    /** Colored by `--dialog-shell-icon-color`. */
    readonly icon = input<string>();
    readonly closeDisabled = input<boolean>(false);
    /** What ✕ closes the dialog with; none by default, like Esc and the backdrop. */
    readonly closeResult = input<unknown>(undefined);

    /**
     * Holds `disableClose` on while `closeDisabled` is on, so Esc and the backdrop are blocked too.
     * The cleanup puts back the opener's value when `closeDisabled` turns off or the shell is destroyed.
     */
    private readonly blockEscAndBackdropWhileCloseDisabled = effect((onCleanup) => {
        const dialogRef = this.dialogRef;
        if (!dialogRef || !this.closeDisabled()) return;
        const openerDisableClose = dialogRef.disableClose;
        dialogRef.disableClose = true;
        onCleanup(() => {
            dialogRef.disableClose = openerDisableClose;
        });
    });

    // Optional for previews and tests. Declared before `titleId`, which reads it.
    private readonly dialogRef = inject(DialogRef, { optional: true });
    protected readonly titleId = this.dialogRef?.config?.ariaLabelledBy ?? null;

    // The opener's `disableClose` doesn't cover this button; `closeDisabled` does.
    close(): void {
        if (!this.dialogRef || this.closeDisabled()) return;
        this.dialogRef.close(this.closeResult());
    }
}
