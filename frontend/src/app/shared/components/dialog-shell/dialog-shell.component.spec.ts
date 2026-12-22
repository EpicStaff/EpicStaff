import { DialogRef } from '@angular/cdk/dialog';
import { ScrollDispatcher } from '@angular/cdk/scrolling';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { EMPTY, Observable, of, Subject } from 'rxjs';

import { DialogShellBeforeClose, DialogShellComponent } from './dialog-shell.component';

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
            [beforeClose]="beforeClose()"
            [showClose]="showClose()"
            [closeOnBackdrop]="closeOnBackdrop()"
        >
            <p>Form</p>
        </app-dialog-shell>
    `,
})
class HostComponent {
    readonly closeDisabled = signal(false);
    readonly closeResult = signal<unknown>(undefined);
    readonly beforeClose = signal<DialogShellBeforeClose | undefined>(undefined);
    readonly showClose = signal(true);
    readonly closeOnBackdrop = signal(true);
}

@Component({
    imports: [DialogShellComponent],
    template: `
        <app-dialog-shell dialogTitle="Create collection">
            <div dialogHeaderCenter>Steps</div>
            <nav dialogBodyHeader>Tabs</nav>
            <p>Form</p>
        </app-dialog-shell>
    `,
})
class SlotsHostComponent {}

interface DialogRefFake {
    close: ReturnType<typeof vi.fn>;
    disableClose: boolean | undefined;
    config: { ariaLabelledBy?: string | null };
    backdropClick: Subject<MouseEvent>;
    keydownEvents: Subject<KeyboardEvent>;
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
    return {
        close: vi.fn(),
        disableClose: true,
        config: { ariaLabelledBy: 'title-7' },
        backdropClick: new Subject<MouseEvent>(),
        keydownEvents: new Subject<KeyboardEvent>(),
        ...overrides,
    };
}

function setBeforeClose(
    fixture: ComponentFixture<HostComponent>,
    beforeClose: DialogShellBeforeClose | undefined
): void {
    fixture.componentInstance.beforeClose.set(beforeClose);
    fixture.detectChanges();
}

/** Lets a Promise answer from `beforeClose` settle. */
function settle(): Promise<void> {
    return new Promise((resolve) => setTimeout(resolve));
}

function shellOf(fixture: ComponentFixture<unknown>): DialogShellComponent {
    return fixture.debugElement.query(By.directive(DialogShellComponent)).componentInstance;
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

        // `:empty` hides both, so a dialog without them keeps the body's top padding and the title's full width.
        it.each<[string, string, new () => unknown, boolean]>([
            ['body header', '.dialog-shell__body-header', HostComponent, true],
            ['body header', '.dialog-shell__body-header', SlotsHostComponent, false],
            ['header centre', '.dialog-shell__header-center', HostComponent, true],
            ['header centre', '.dialog-shell__header-center', SlotsHostComponent, false],
        ])('leaves the %s empty, so hidden, only when it is not given: %s', (_case, selector, host, empty) => {
            const fixture = render(null, host);

            expect(element(fixture, selector).matches(':empty')).toBe(empty);
        });
    });

    // A Retry or similar control that disappears would otherwise drop the focus out of the dialog.
    it('moves the focus to its close button on request', () => {
        const fixture = render(null);

        shellOf(fixture).focusCloseButton();

        expect(document.activeElement).toBe(closeButton(fixture));
    });

    describe('beforeClose', () => {
        function escape(init: KeyboardEventInit = {}): KeyboardEvent {
            return new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, ...init });
        }

        it.each<[string, () => boolean | Promise<boolean> | Observable<boolean>, boolean]>([
            ['true', () => true, true],
            ['a Promise of true', () => Promise.resolve(true), true],
            ['an Observable of true', () => of(true), true],
            ['false', () => false, false],
            ['a Promise of false', () => Promise.resolve(false), false],
            ['an Observable of false', () => of(false), false],
            ['an empty Observable', () => EMPTY, false],
        ])(
            'closes from the close button with its result when asked and answered %s: %s',
            async (_case, answer, closes) => {
                const dialogRef = fakeDialogRef();
                const fixture = render(dialogRef);
                fixture.componentInstance.closeResult.set({ changed: true });
                const beforeClose = vi.fn(answer);
                setBeforeClose(fixture, beforeClose);

                closeButton(fixture)!.click();
                await settle();

                expect(beforeClose).toHaveBeenCalledTimes(1);
                expect(dialogRef.close.mock.calls).toEqual(closes ? [[{ changed: true }]] : []);
            }
        );

        it.each<[string, (dialogRef: DialogRefFake) => void]>([
            ['Esc', (dialogRef) => dialogRef.keydownEvents.next(escape())],
            ['a backdrop click', (dialogRef) => dialogRef.backdropClick.next(new MouseEvent('click'))],
        ])('asks on %s and closes on yes with the result the close button would give', (_case, dismiss) => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            fixture.componentInstance.closeResult.set({ changed: true });
            const beforeClose = vi.fn(() => true);
            setBeforeClose(fixture, beforeClose);

            dismiss(dialogRef);

            expect(beforeClose).toHaveBeenCalledTimes(1);
            expect(dialogRef.close.mock.calls).toEqual([[{ changed: true }]]);
        });

        it.each<[string, () => KeyboardEvent]>([
            ['with a modifier key', () => escape({ shiftKey: true })],
            [
                'already handled inside the dialog',
                () => {
                    const event = escape();
                    event.preventDefault();
                    return event;
                },
            ],
        ])('ignores Esc %s', (_case, event) => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const beforeClose = vi.fn(() => true);
            setBeforeClose(fixture, beforeClose);

            dialogRef.keydownEvents.next(event());

            expect(beforeClose).not.toHaveBeenCalled();
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        // Otherwise the CDK would close the dialog on Esc and the backdrop by itself, without asking.
        it('holds disableClose on while set and puts back the opener setting when unset', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);

            setBeforeClose(fixture, () => true);
            expect(dialogRef.disableClose).toBe(true);

            setBeforeClose(fixture, undefined);
            expect(dialogRef.disableClose).toBe(false);
        });

        it('puts back the opener disableClose when the shell is destroyed', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);
            setBeforeClose(fixture, () => true);

            fixture.destroy();

            expect(dialogRef.disableClose).toBe(false);
        });

        // A second ✕ would otherwise open a second unsaved-changes prompt over the first.
        it('does not ask again while it is still asking, and closes once on the answer', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const answer = new Subject<boolean>();
            const beforeClose = vi.fn(() => answer);
            setBeforeClose(fixture, beforeClose);

            closeButton(fixture)!.click();
            closeButton(fixture)!.click();
            dialogRef.keydownEvents.next(escape());
            answer.next(true);

            expect(beforeClose).toHaveBeenCalledTimes(1);
            expect(dialogRef.close).toHaveBeenCalledTimes(1);
        });

        it('does not ask while close is disabled', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const beforeClose = vi.fn(() => true);
            setBeforeClose(fixture, beforeClose);
            setCloseDisabled(fixture, true);

            // Call the handler directly too: a disabled native button swallows a click before it.
            shellOf(fixture).close();
            dialogRef.keydownEvents.next(escape());
            dialogRef.backdropClick.next(new MouseEvent('click'));

            expect(beforeClose).not.toHaveBeenCalled();
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        it('does not close on a yes that comes after close was disabled', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const answer = new Subject<boolean>();
            setBeforeClose(fixture, () => answer);

            closeButton(fixture)!.click();
            setCloseDisabled(fixture, true);
            answer.next(true);

            expect(dialogRef.close).not.toHaveBeenCalled();
        });
        // A dialog that saves while it asks (e.g. Save from the unsaved-changes question) reports what it saved.
        it('closes with the result bound by the time the answer comes, not the one when it asked', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const answer = new Subject<boolean>();
            fixture.componentInstance.closeResult.set({ changed: false });
            setBeforeClose(fixture, () => answer);

            dialogRef.keydownEvents.next(escape());
            fixture.componentInstance.closeResult.set({ changed: true });
            fixture.detectChanges();
            answer.next(true);

            expect(dialogRef.close.mock.calls).toEqual([[{ changed: true }]]);
        });
    });

    describe('a dialog with its own Cancel, or one a stray click must not lose', () => {
        function escape(): KeyboardEvent {
            return new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
        }

        it('shows no close button with showClose off', () => {
            const fixture = render(fakeDialogRef());
            fixture.componentInstance.showClose.set(false);
            fixture.detectChanges();

            expect(closeButton(fixture)).toBeNull();
        });

        it('ignores the backdrop with closeOnBackdrop off, while Esc still closes with its result', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);
            fixture.componentInstance.closeResult.set({ changed: true });
            fixture.componentInstance.closeOnBackdrop.set(false);
            fixture.detectChanges();

            dialogRef.backdropClick.next(new MouseEvent('click'));
            // Otherwise the CDK would close the dialog on the backdrop by itself.
            expect(dialogRef.disableClose).toBe(true);
            expect(dialogRef.close).not.toHaveBeenCalled();

            dialogRef.keydownEvents.next(escape());
            expect(dialogRef.close.mock.calls).toEqual([[{ changed: true }]]);
        });

        // Otherwise the CDK would close it on Esc and the backdrop with no result, losing what ✕ would report.
        it.each<[string, (dialogRef: DialogRefFake) => void]>([
            ['Esc', (dialogRef) => dialogRef.keydownEvents.next(escape())],
            ['a backdrop click', (dialogRef) => dialogRef.backdropClick.next(new MouseEvent('click'))],
        ])(
            'closes with its result on %s when only closeResult is bound, even if opened with disableClose',
            (_case, dismiss) => {
                const dialogRef = fakeDialogRef({ disableClose: true });
                const fixture = render(dialogRef);
                fixture.componentInstance.closeResult.set(null);
                fixture.detectChanges();

                dismiss(dialogRef);

                expect(dialogRef.close.mock.calls).toEqual([[null]]);
            }
        );

        // A medium dialog that sets none of them keeps the CDK's own Esc and backdrop handling.
        it('leaves Esc and the backdrop to the dialog when it sets none of beforeClose, closeOnBackdrop and closeResult', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);

            dialogRef.keydownEvents.next(escape());
            dialogRef.backdropClick.next(new MouseEvent('click'));

            expect(dialogRef.close).not.toHaveBeenCalled();
            expect(dialogRef.disableClose).toBe(false);
            expect(closeButton(fixture)).not.toBeNull();
        });
    });
});
