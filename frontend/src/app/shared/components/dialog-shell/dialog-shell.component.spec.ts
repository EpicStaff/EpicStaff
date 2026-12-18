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

function fakeDialogRef(): DialogRefFake {
    return { close: vi.fn(), disableClose: true, config: { ariaLabelledBy: 'title-7' } };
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
});
