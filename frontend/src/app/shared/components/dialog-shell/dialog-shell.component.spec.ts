import { DialogRef } from '@angular/cdk/dialog';
import { ScrollDispatcher } from '@angular/cdk/scrolling';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';

import { DialogShellComponent } from './dialog-shell.component';

// jsdom has no ResizeObserver; the overflow tooltip on the dialog title only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

@Component({
    imports: [DialogShellComponent],
    template: `
        <app-dialog-shell
            dialogTitle="Create secret"
            [closeDisabled]="closeDisabled()"
            [closeResult]="closeResult()"
        >
            <p>Form</p>
        </app-dialog-shell>
    `,
})
class HostComponent {
    readonly closeDisabled = signal(false);
    readonly closeResult = signal<unknown>(undefined);
}

@Component({
    imports: [DialogShellComponent],
    template: `
        <app-dialog-shell dialogTitle="Edit agent">
            <button
                dialogHeaderActions
                data-test="header-action"
            >
                Help
            </button>
            <nav
                dialogBodyHeader
                data-test="tabs"
            >
                Tabs
            </nav>
            <p data-test="body">Form</p>
            <button
                dialogFooterStart
                data-test="footer-start"
            >
                Delete
            </button>
            <button
                dialogFooter="cancel"
                data-test="cancel"
            >
                Cancel
            </button>
            <button
                dialogFooter
                data-test="save"
            >
                Save
            </button>
        </app-dialog-shell>
    `,
})
class SlotsHostComponent {}

interface DialogRefFake {
    close: ReturnType<typeof vi.fn>;
    disableClose: boolean | undefined;
    config: { ariaLabelledBy?: string | null };
}

function render(dialogRef: DialogRefFake | null): ComponentFixture<HostComponent>;
function render<Host>(dialogRef: DialogRefFake | null, host: new () => Host): ComponentFixture<Host>;
function render(dialogRef: DialogRefFake | null, host: new () => unknown = HostComponent): ComponentFixture<unknown> {
    TestBed.configureTestingModule({
        imports: [host],
        providers: [
            // The close icon loads its SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            ...(dialogRef ? [{ provide: DialogRef, useValue: dialogRef }] : []),
        ],
    });
    const fixture = TestBed.createComponent(host);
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
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));
    afterEach(() => vi.unstubAllGlobals());

    // disableClose only blocks Esc and the backdrop; the explicit close button still closes the dialog.
    it('closes with no result from its close button, even in a dialog opened with disableClose', () => {
        const dialogRef = fakeDialogRef();
        const fixture = render(dialogRef);

        closeButton(fixture)!.click();

        expect(dialogRef.close).toHaveBeenCalledTimes(1);
        expect(dialogRef.close.mock.calls[0][0]).toBeUndefined();
    });

    // A dialog whose ✕ must still report something (e.g. that it changed data) sets `closeResult`.
    it('closes with the result it is given from its close button', () => {
        const dialogRef = fakeDialogRef();
        const fixture = render(dialogRef);
        fixture.componentInstance.closeResult.set({ changed: true });
        fixture.detectChanges();

        closeButton(fixture)!.click();

        expect(dialogRef.close.mock.calls).toEqual([[{ changed: true }]]);
    });

    it('does not close while the close button is disabled, even with a result to close with', () => {
        const dialogRef = fakeDialogRef();
        const fixture = render(dialogRef);
        fixture.componentInstance.closeResult.set({ changed: true });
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

    // The title is cut to one line, so the tooltip is the only place a long title can be read in full.
    it('offers the full dialog title as the tooltip of its title', () => {
        const fixture = render(null);

        const tooltip = fixture.debugElement.query(By.css('h2')).injector.get(MatTooltip);

        expect(tooltip.message).toBe('Create secret');
    });

    // A picker list opened from the body is an overlay; it follows the body's scroll only through this registration.
    it('registers its body as the scroll container of what it holds', () => {
        const fixture = render(null);
        const shell = fixture.nativeElement as HTMLElement;

        const containers = TestBed.inject(ScrollDispatcher).getAncestorScrollContainers(shell.querySelector('p')!);

        expect(containers.map((container) => container.getElementRef().nativeElement)).toEqual([
            shell.querySelector('.dialog-shell__body'),
        ]);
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

    describe('slots', () => {
        function element(fixture: ComponentFixture<unknown>, selector: string): HTMLElement {
            return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(selector)!;
        }

        function follows(earlier: HTMLElement, later: HTMLElement): boolean {
            return Boolean(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING);
        }

        it('puts header actions in the header between the title and the close button', () => {
            const fixture = render(null, SlotsHostComponent);
            const action = element(fixture, '[data-test="header-action"]');

            expect(action.closest('header')).not.toBeNull();
            expect(follows(element(fixture, 'h2'), action)).toBe(true);
            expect(follows(action, element(fixture, '[data-test="dialog-shell-close-button"]'))).toBe(true);
        });

        // The body scrolls; the body header (e.g. tabs) stays above it.
        it('puts the body header above the body, outside it', () => {
            const fixture = render(null, SlotsHostComponent);
            const tabs = element(fixture, '[data-test="tabs"]');
            const body = element(fixture, '[data-test="body"]').parentElement!;

            expect(body.contains(tabs)).toBe(false);
            expect(follows(tabs, body)).toBe(true);
        });

        // `:empty` hides the body header, so a dialog without one keeps the body's own top padding.
        it.each<[string, new () => unknown, boolean]>([
            ['without a body header', HostComponent, true],
            ['with a body header', SlotsHostComponent, false],
        ])('leaves the body header empty, so hidden, only in a dialog %s', (_case, host, empty) => {
            const fixture = render(null, host);

            expect(element(fixture, '.dialog-shell__body-header').matches(':empty')).toBe(empty);
        });

        it('puts footer-start items in the footer before Cancel and the main action', () => {
            const fixture = render(null, SlotsHostComponent);
            const footerStart = element(fixture, '[data-test="footer-start"]');

            expect(footerStart.closest('footer')).not.toBeNull();
            expect(follows(footerStart, element(fixture, '[data-test="cancel"]'))).toBe(true);
            expect(follows(footerStart, element(fixture, '[data-test="save"]'))).toBe(true);
        });
    });
});
