import { FocusOrigin } from '@angular/cdk/a11y';
import { DialogRef } from '@angular/cdk/dialog';
import { hasModifierKey } from '@angular/cdk/keycodes';
import { CdkScrollable } from '@angular/cdk/scrolling';
import { Component, DestroyRef, inject, input, signal, viewChild } from '@angular/core';
import { takeUntilDestroyed } from '@angular/core/rxjs-interop';
import { MatTooltip } from '@angular/material/tooltip';
import { defaultIfEmpty, filter, finalize, from, map, merge, Observable, of, take, tap } from 'rxjs';

import { TooltipOnOverflowDirective } from '../../directives/tooltip-on-overflow.directive';
import { AppSvgIconComponent } from '../app-svg-icon/app-svg-icon.component';
import { IconButtonComponent } from '../buttons/icon-button/icon-button.component';

export type DialogShellSize = 'medium' | 'large';

export type DialogShellBodyLayout = 'scroll' | 'fill';

/** `{ result }` closes with that result instead of `closeResult`. */
export type DialogShellCloseDecision = boolean | { result: unknown };

/** An empty Observable counts as `false`. */
export type DialogShellBeforeClose = () =>
    | DialogShellCloseDecision
    | Promise<DialogShellCloseDecision>
    | Observable<DialogShellCloseDecision>;

/**
 * Frame of every dialog: header, body, footer, and one closing path for ✕, Esc and the backdrop.
 * See docs/dialogs/dialog-shell.md.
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
    readonly subtitle = input<string>();
    /** Colored by `--dialog-shell-icon-color`. */
    readonly icon = input<string>();
    readonly size = input<DialogShellSize>('medium');
    readonly bodyLayout = input<DialogShellBodyLayout>('scroll');
    readonly showClose = input<boolean>(true);
    /** Ignores backdrop clicks only; the opener's `disableClose` would hand all closing to the dialog. */
    readonly closeOnBackdrop = input<boolean>(true);
    readonly closeDisabled = input<boolean>(false);
    /** Read at close time, so a value bound while `beforeClose` asks is the one used. */
    readonly closeResult = input<unknown>(undefined);
    readonly beforeClose = input<DialogShellBeforeClose>();

    private readonly closeButton = viewChild(IconButtonComponent);

    private readonly askingBeforeClose = signal(false);
    readonly isAskingBeforeClose = this.askingBeforeClose.asReadonly();

    // Optional for previews and tests. Declared before `titleId`, which reads it.
    private readonly dialogRef = inject(DialogRef, { optional: true });
    protected readonly titleId = this.dialogRef?.config?.ariaLabelledBy ?? null;

    /** The opener passed `disableClose: true`: the dialog handles Esc and the backdrop; read before the shell sets it. */
    private readonly dialogClosesItself = this.dialogRef?.disableClose === true;

    private readonly destroyRef = inject(DestroyRef);

    constructor() {
        this.routeEscAndBackdropThroughShell();
    }

    // The opener's `disableClose` doesn't cover this button; `closeDisabled` does.
    close(): void {
        this.requestClose();
    }

    /**
     * Without this, pressing a closing button blurs the focused field, its error appears, the dialog grows and the
     * button moves from under the pointer before the click lands. Not with `beforeClose`: it may compare values that
     * some fields commit on blur.
     */
    protected keepFieldFocused(event: MouseEvent): void {
        if (!this.beforeClose()) event.preventDefault();
    }

    protected onFooterMousedown(event: MouseEvent): void {
        if ((event.target as Element).closest('[dialogFooter="cancel"]')) this.keepFieldFocused(event);
    }

    /** For a dialog that removes the focused control (e.g. Retry while loading) and must keep the focus inside. */
    focusCloseButton(): void {
        this.closeButton()?.focus();
    }

    // `disableClose` keeps CDK from closing on Esc and the backdrop itself.
    private routeEscAndBackdropThroughShell(): void {
        const dialogRef = this.dialogRef;
        if (!dialogRef || this.dialogClosesItself) return;
        dialogRef.disableClose = true;
        merge(
            dialogRef.backdropClick.pipe(
                filter(() => this.closeOnBackdrop()),
                map((): FocusOrigin => 'mouse')
            ),
            dialogRef.keydownEvents.pipe(
                // A picker inside the dialog that took the Esc marks it as handled.
                filter((event) => event.key === 'Escape' && !hasModifierKey(event) && !event.defaultPrevented),
                tap((event) => event.preventDefault()),
                map((): FocusOrigin => 'keyboard')
            )
        )
            .pipe(takeUntilDestroyed(this.destroyRef))
            .subscribe((focusOrigin) => this.requestClose(focusOrigin));
        this.destroyRef.onDestroy(() => {
            dialogRef.disableClose = false;
        });
    }

    private requestClose(focusOrigin?: FocusOrigin): void {
        const dialogRef = this.dialogRef;
        if (!dialogRef || this.closeDisabled() || this.askingBeforeClose()) return;
        const beforeClose = this.beforeClose();
        if (!beforeClose) {
            closeDialog(dialogRef, this.closeResult(), focusOrigin);
            return;
        }
        this.askingBeforeClose.set(true);
        let decision: ReturnType<DialogShellBeforeClose>;
        try {
            decision = beforeClose();
        } catch (error) {
            this.askingBeforeClose.set(false);
            throw error;
        }
        (isSyncDecision(decision) ? of(decision) : from(decision))
            .pipe(
                take(1),
                defaultIfEmpty<DialogShellCloseDecision, false>(false),
                finalize(() => this.askingBeforeClose.set(false)),
                takeUntilDestroyed(this.destroyRef)
            )
            .subscribe((answer) => {
                if (answer === false || this.closeDisabled()) return;
                closeDialog(dialogRef, answer === true ? this.closeResult() : answer.result, focusOrigin);
            });
    }
}

function isSyncDecision(decision: ReturnType<DialogShellBeforeClose>): decision is DialogShellCloseDecision {
    return typeof decision === 'boolean' || 'result' in decision;
}

// Esc and the backdrop restore focus with the origin CDK itself would use.
function closeDialog(dialogRef: DialogRef, result: unknown, focusOrigin: FocusOrigin | undefined): void {
    if (focusOrigin) dialogRef.close(result, { focusOrigin });
    else dialogRef.close(result);
}
