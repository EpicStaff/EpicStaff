import { DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { Component, computed, DestroyRef, effect, inject, input, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { defaultIfEmpty, filter, finalize, from, merge, Observable, of, take, tap } from 'rxjs';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { IconButtonComponent } from '../buttons/icon-button/icon-button.component';

export type DialogShellSize = 'medium' | 'large';

export type DialogShellBodyLayout = 'scroll' | 'fill';

/** Answers whether the dialog may close; an empty Observable counts as no. */
export type DialogShellBeforeClose = () => boolean | Promise<boolean> | Observable<boolean>;

/**
 * Frame of every dialog. Medium (form) and small (confirmation) dialogs open with `dialogShellConfig()`;
 * large (full-screen) dialogs set `size="large"` and open with `largeDialogShellConfig()`.
 * Footer buttons go in visual order: `dialogFooter="cancel"` first, the main action last. A large dialog has no footer:
 * its actions go in `dialogHeaderActions`.
 * More slots: `dialogTitleStart` / `dialogTitleEnd` (next to the title, e.g. a Back arrow or a count),
 * `dialogHeaderCenter` (header, centred between the title and the actions, e.g. a wizard stepper),
 * `dialogHeaderActions` (header, between the title and ✕), `dialogBodyHeader` (above the body, stays put
 * while the body scrolls, e.g. tabs) and `dialogFooterStart` (left side of the footer; Cancel then stays on the right).
 * A slot item inside `@if` / `@for` reaches its slot only when it is the block's one root element.
 * `bodyLayout="fill"` drops the body's padding and scroll, for content that lays out its own panes.
 * A dialog that must not close while it is busy binds `closeDisabled`: it blocks ✕, Esc and the backdrop.
 * A dialog that must ask first (unsaved changes) binds `beforeClose`: ✕, Esc and the backdrop close only on its yes.
 * A form that a stray click mustn't lose sets `closeOnBackdrop` off; Esc then still closes it like ✕.
 * A dialog with its own Cancel/Close sets `showClose` off (the rule for large dialogs; medium ones keep ✕).
 * `disableClose` from the opener blocks only Esc and the backdrop, and not once `beforeClose`, `closeOnBackdrop` off or
 * `closeResult` route them through ✕; ✕ always closes.
 */
@Component({
    selector: 'app-dialog-shell',
    imports: [AppSvgIconComponent, CdkScrollable, IconButtonComponent, MatTooltip, TooltipOnOverflowDirective],
    templateUrl: './dialog-shell.component.html',
    styleUrls: ['./dialog-shell.component.scss'],
    host: {
        '[class.dialog-shell--large]': "size() === 'large'",
    },
})
export class DialogShellComponent {
    // Not `title`: a static `title` attribute would become the native tooltip of the whole dialog.
    readonly dialogTitle = input.required<string>();
    /** A line under the title, e.g. a description or the organization's name. */
    readonly subtitle = input<string>();
    /** Colored by `--dialog-shell-icon-color`. */
    readonly icon = input<string>();
    /** `large` fills the pane opened by `largeDialogShellConfig()`. */
    readonly size = input<DialogShellSize>('medium');
    readonly bodyLayout = input<DialogShellBodyLayout>('scroll');
    /** Off for a dialog with its own Cancel or Close button; Esc (and the backdrop) still close it. */
    readonly showClose = input<boolean>(true);
    /**
     * Off for a form that a stray click next to it mustn't lose; Esc still closes it, through `closeResult`,
     * `beforeClose` and `closeDisabled` as ✕ would. Use it instead of the opener's `disableClose`, which blocks Esc too.
     */
    readonly closeOnBackdrop = input<boolean>(true);
    readonly closeDisabled = input<boolean>(false);
    /** What ✕, Esc and the backdrop close the dialog with; none by default. Read when the dialog closes. */
    readonly closeResult = input<unknown>(undefined);
    /** Asked before ✕, Esc or the backdrop closes the dialog. */
    readonly beforeClose = input<DialogShellBeforeClose>();

    private readonly closeButton = viewChild(IconButtonComponent);

    /**
     * Esc and the backdrop go the way ✕ goes, instead of the dialog's own handling: when `beforeClose` must ask,
     * `closeOnBackdrop` is off or `closeResult` is set (the dialog's own handling would close with no result).
     */
    private readonly handlesEscAndBackdrop = computed(
        () => this.beforeClose() !== undefined || !this.closeOnBackdrop() || this.closeResult() !== undefined
    );

    /**
     * Holds `disableClose` on while `closeDisabled` is on or the shell handles Esc and the backdrop itself, so the
     * dialog doesn't close by itself on either. The cleanup puts back the opener's value when neither applies any more
     * or the shell is destroyed.
     */
    private readonly holdEscAndBackdrop = effect((onCleanup) => {
        const dialogRef = this.dialogRef;
        if (!dialogRef || !(this.closeDisabled() || this.handlesEscAndBackdrop())) return;
        const openerDisableClose = dialogRef.disableClose;
        dialogRef.disableClose = true;
        onCleanup(() => {
            dialogRef.disableClose = openerDisableClose;
        });
    });

    /** `closeDisabled` still blocks both; the opener's `disableClose` no longer does. */
    private readonly routeEscAndBackdropThroughClose = effect((onCleanup) => {
        const dialogRef = this.dialogRef;
        if (!dialogRef || !this.handlesEscAndBackdrop()) return;
        const subscription = merge(
            dialogRef.backdropClick.pipe(filter(() => this.closeOnBackdrop())),
            dialogRef.keydownEvents.pipe(
                // A picker inside the dialog that took the Esc marks it as handled.
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                tap((event) => event.preventDefault())
            )
        ).subscribe(() => this.requestClose());
        onCleanup(() => subscription.unsubscribe());
    });

    // Optional for previews and tests. Declared before `titleId`, which reads it.
    private readonly dialogRef = inject(DialogRef, { optional: true });
    protected readonly titleId = this.dialogRef?.config?.ariaLabelledBy ?? null;

    private readonly destroyRef = inject(DestroyRef);
    // A second ✕ or Esc while `beforeClose` is still asking doesn't ask again.
    private isAskingBeforeClose = false;

    // The opener's `disableClose` doesn't cover this button; `closeDisabled` does.
    close(): void {
        this.requestClose();
    }

    /** For a dialog that removes the focused control (e.g. Retry while loading) and must keep the focus inside. */
    focusCloseButton(): void {
        this.closeButton()?.focus();
    }

    // `closeResult` is read only once the dialog closes, so a result bound while `beforeClose` asks is the one used.
    private requestClose(): void {
        const dialogRef = this.dialogRef;
        if (!dialogRef || this.closeDisabled() || this.isAskingBeforeClose) return;
        const beforeClose = this.beforeClose();
        if (!beforeClose) {
            dialogRef.close(this.closeResult());
            return;
        }
        this.isAskingBeforeClose = true;
        const answer = beforeClose();
        (typeof answer === 'boolean' ? of(answer) : from(answer))
            .pipe(
                take(1),
                defaultIfEmpty(false),
                finalize(() => {
                    this.isAskingBeforeClose = false;
                }),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((mayClose) => {
                if (mayClose && !this.closeDisabled()) dialogRef.close(this.closeResult());
            });
    }
}
