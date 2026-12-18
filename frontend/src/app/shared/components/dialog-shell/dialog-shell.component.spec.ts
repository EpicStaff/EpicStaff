import { DialogRef } from '@angular/cdk/dialog';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { DialogShellComponent } from './dialog-shell.component';

@Component({
    imports: [DialogShellComponent],
    template: `
        <app-dialog-shell
            dialogTitle="Create secret"
            [closeDisabled]="closeDisabled()"
        >
            <p>Form</p>
        </app-dialog-shell>
    `,
})
class HostComponent {
    readonly closeDisabled = signal(false);
}

interface DialogRefFake {
    close: ReturnType<typeof vi.fn>;
    disableClose: boolean | undefined;
    config: { ariaLabelledBy?: string | null };
}

function render(dialogRef: DialogRefFake | null): ComponentFixture<HostComponent> {
    TestBed.configureTestingModule({
        imports: [HostComponent],
        providers: [
            // The close icon loads its SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            ...(dialogRef ? [{ provide: DialogRef, useValue: dialogRef }] : []),
        ],
    });
    const fixture = TestBed.createComponent(HostComponent);
    fixture.detectChanges();
    return fixture;
}

function fakeDialogRef(overrides: Partial<DialogRefFake> = {}): DialogRefFake {
    return { close: vi.fn(), disableClose: true, config: { ariaLabelledBy: 'title-7' }, ...overrides };
}

function setCloseDisabled(fixture: ComponentFixture<HostComponent>, closeDisabled: boolean): void {
    fixture.componentInstance.closeDisabled.set(closeDisabled);
    fixture.detectChanges();
}

/** The dialog's accessible name points at this element through `aria-labelledby`. */
function titleId(fixture: ComponentFixture<HostComponent>): string | null {
    return (fixture.nativeElement as HTMLElement).querySelector('h2')!.getAttribute('id');
}

/** The native button inside the shared icon button; a click on the host does not reach it. */
function closeButton(fixture: ComponentFixture<HostComponent>): HTMLButtonElement | null {
    return (fixture.nativeElement as HTMLElement).querySelector('[data-test="dialog-shell-close-button"] button');
}

describe('DialogShellComponent', () => {
    // disableClose only blocks Esc and the backdrop; the explicit close button still closes the dialog.
    it('closes with no result from its close button, even in a dialog opened with disableClose', () => {
        const dialogRef = fakeDialogRef();
        const fixture = render(dialogRef);

        closeButton(fixture)!.click();

        expect(dialogRef.close).toHaveBeenCalledTimes(1);
        expect(dialogRef.close.mock.calls[0]).toEqual([]);
    });

    it('does not close while the close button is disabled', () => {
        const dialogRef = fakeDialogRef();
        const fixture = render(dialogRef);
        fixture.componentInstance.closeDisabled.set(true);
        fixture.detectChanges();

        // Call the handler directly too: a disabled native button swallows a click before it.
        closeButton(fixture)!.click();
        fixture.debugElement.query(By.directive(DialogShellComponent)).componentInstance.close();

        expect(dialogRef.close).not.toHaveBeenCalled();
    });

    it('renders outside a dialog without failing on close', () => {
        const fixture = render(null);

        expect(() => closeButton(fixture)!.click()).not.toThrow();
    });

    describe('accessible name', () => {
        it('gives its title the id the dialog is labelled by', () => {
            const fixture = render(fakeDialogRef({ config: { ariaLabelledBy: 'dialog-shell-title-3' } }));

            expect(titleId(fixture)).toBe('dialog-shell-title-3');
        });

        it.each([
            ['outside a dialog', null],
            ['in a dialog opened without a title id', fakeDialogRef({ config: {} })],
        ])('gives its title no id %s', (_case, dialogRef) => {
            const fixture = render(dialogRef);

            expect(titleId(fixture)).toBeNull();
        });
    });

    // ✕ is covered by `close()`; Esc and the backdrop are blocked only through the dialog's `disableClose`.
    describe('Esc and the backdrop while close is disabled', () => {
        it('blocks them while busy and lets them close again afterwards', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);

            setCloseDisabled(fixture, true);
            expect(dialogRef.disableClose).toBe(true);

            setCloseDisabled(fixture, false);
            expect(dialogRef.disableClose).toBe(false);
        });

        it('keeps them blocked after a busy period in a dialog opened with disableClose', () => {
            const dialogRef = fakeDialogRef({ disableClose: true });
            const fixture = render(dialogRef);

            setCloseDisabled(fixture, true);
            setCloseDisabled(fixture, false);

            expect(dialogRef.disableClose).toBe(true);
        });

        it('puts back the opener setting when the shell is destroyed while busy', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);
            setCloseDisabled(fixture, true);

            fixture.destroy();

            expect(dialogRef.disableClose).toBe(false);
        });

        it('stays usable outside a dialog while busy', () => {
            const fixture = render(null);

            expect(() => setCloseDisabled(fixture, true)).not.toThrow();
        });
    });
});
