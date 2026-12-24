import { Dialog, DIALOG_DATA, DialogRef } from '@angular/cdk/dialog';
import { OverlayContainer } from '@angular/cdk/overlay';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, inject } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { DialogShellBeforeClose, DialogShellComponent } from './dialog-shell.component';
import { dialogShellConfig } from './dialog-shell.config';

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

interface ShellDialogOptions {
    beforeClose?: DialogShellBeforeClose;
    closeOnBackdrop?: boolean;
}

@Component({
    imports: [DialogShellComponent],
    template: `
        <app-dialog-shell
            dialogTitle="Rename flow"
            closeResult="dismissed"
            [beforeClose]="options.beforeClose"
            [closeOnBackdrop]="options.closeOnBackdrop ?? true"
        >
            <p>Form</p>
        </app-dialog-shell>
    `,
})
class ShellDialogComponent {
    readonly options = inject<ShellDialogOptions>(DIALOG_DATA);
}

/** The shell inside a dialog opened through the real CDK `Dialog`, with its real overlay, backdrop and keyboard. */
describe('DialogShellComponent in a CDK dialog', () => {
    let dialogRef: DialogRef<unknown, ShellDialogComponent>;
    let closedWith: unknown[];

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        // The close icon loads its SVG over HTTP.
        TestBed.configureTestingModule({ providers: [provideHttpClient(), provideHttpClientTesting()] });
    });

    afterEach(() => {
        TestBed.inject(Dialog).closeAll();
        TestBed.inject(OverlayContainer).getContainerElement().innerHTML = '';
        vi.unstubAllGlobals();
    });

    function open(options: ShellDialogOptions, config: { disableClose?: boolean } = {}): void {
        dialogRef = TestBed.inject(Dialog).open(ShellDialogComponent, dialogShellConfig({ ...config, data: options }));
        closedWith = [];
        dialogRef.closed.subscribe((result) => closedWith.push(result));
        TestBed.tick();
    }

    function isOpen(): boolean {
        return TestBed.inject(Dialog).openDialogs.includes(dialogRef);
    }

    function pressEscape(): void {
        // CDK reads the keyboard on the document, for the dialog on top, and tells Esc by its key code.
        document.body.dispatchEvent(
            new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
        );
        TestBed.tick();
    }

    function clickBackdrop(): void {
        document.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click();
        TestBed.tick();
    }

    function clickCloseButton(): void {
        document.querySelector<HTMLButtonElement>('[data-test="dialog-shell-close-button"] button')!.click();
        TestBed.tick();
    }

    // Otherwise CDK would close the dialog on Esc and the backdrop by itself, past an unsaved-changes question.
    it.each<[string, () => void]>([
        ['Esc', pressEscape],
        ['a backdrop click', clickBackdrop],
    ])('asks before closing on %s, stays open on no and closes with its result on yes', (_case, dismiss) => {
        let mayClose = false;
        const beforeClose = vi.fn(() => mayClose);
        open({ beforeClose });

        dismiss();
        expect(beforeClose).toHaveBeenCalledTimes(1);
        expect(isOpen()).toBe(true);

        mayClose = true;
        dismiss();
        expect(isOpen()).toBe(false);
        expect(closedWith).toEqual(['dismissed']);
    });

    it('stays open on a backdrop click with closeOnBackdrop off, and closes on Esc', () => {
        open({ closeOnBackdrop: false });

        clickBackdrop();
        expect(isOpen()).toBe(true);

        pressEscape();
        expect(closedWith).toEqual(['dismissed']);
    });

    // An opener that passes disableClose closes the dialog itself; only ✕ is the shell's.
    it('stays open on Esc and on a backdrop click when opened with disableClose, and closes from its close button', () => {
        open({}, { disableClose: true });

        pressEscape();
        clickBackdrop();
        expect(isOpen()).toBe(true);

        clickCloseButton();
        expect(closedWith).toEqual(['dismissed']);
    });
});
