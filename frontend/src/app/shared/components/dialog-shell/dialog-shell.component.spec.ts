import { ScrollDispatcher } from '@angular/cdk/scrolling';
import { provideHttpClient } from '@angular/common/http';
import { provideHttpClientTesting } from '@angular/common/http/testing';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';
import { By } from '@angular/platform-browser';
import { EMPTY, of, Subject } from 'rxjs';

import { DialogShellBeforeClose, DialogShellComponent } from './dialog-shell.component';
import {
    clickBackdrop,
    closeResults,
    createFakeDialogRef,
    FakeDialogRef,
    pressEscape,
    provideFakeDialogRef,
} from './testing/fake-dialog-ref';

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
            <div dialogFooter="cancel"><button type="button">Cancel</button></div>
            <div dialogFooter><button type="button">Save</button></div>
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

function render(dialogRef: FakeDialogRef | null): ComponentFixture<HostComponent>;
function render<Host>(dialogRef: FakeDialogRef | null, host: new () => Host): ComponentFixture<Host>;
function render(dialogRef: FakeDialogRef | null, host: new () => unknown = HostComponent): ComponentFixture<unknown> {
    TestBed.configureTestingModule({
        imports: [host],
        providers: [
            // The close icon loads its SVG over HTTP.
            provideHttpClient(),
            provideHttpClientTesting(),
            ...(dialogRef ? [provideFakeDialogRef(dialogRef)] : []),
        ],
    });
    const fixture = TestBed.createComponent(host);
    fixture.detectChanges();
    return fixture;
}

function fakeDialogRef(overrides: { disableClose?: boolean; ariaLabelledBy?: string } = {}): FakeDialogRef {
    return createFakeDialogRef({ ariaLabelledBy: 'title-7', ...overrides });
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
            const fixture = render(fakeDialogRef({ ariaLabelledBy: 'dialog-shell-title-3' }));

            expect(titleId(fixture)).toBe('dialog-shell-title-3');
        });

        it.each([
            ['outside a dialog', null],
            ['in a dialog opened without a title id', createFakeDialogRef()],
        ])('gives its title no id %s', (_case, dialogRef) => {
            const fixture = render(dialogRef);

            expect(titleId(fixture)).toBeNull();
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

    describe('closing', () => {
        type Way = 'the close button' | 'Esc' | 'a backdrop click';

        function closeBy(way: Way, fixture: ComponentFixture<HostComponent>, dialogRef: FakeDialogRef): void {
            if (way === 'the close button') closeButton(fixture)!.click();
            else if (way === 'Esc') pressEscape(dialogRef);
            else clickBackdrop(dialogRef);
        }

        function withResult(dialogRef: FakeDialogRef): ComponentFixture<HostComponent> {
            const fixture = render(dialogRef);
            fixture.componentInstance.closeResult.set({ changed: true });
            fixture.detectChanges();
            return fixture;
        }

        // Esc and the backdrop pass the focus origin the CDK would have used, so the focus goes back the same way.
        // An opener that passed disableClose closes the dialog itself: the shell leaves it Esc and the backdrop.
        it.each<[string, Way, boolean, unknown[][]]>([
            ['closes a dialog', 'the close button', false, [[{ changed: true }]]],
            ['closes a dialog', 'Esc', false, [[{ changed: true }, { focusOrigin: 'keyboard' }]]],
            ['closes a dialog', 'a backdrop click', false, [[{ changed: true }, { focusOrigin: 'mouse' }]]],
            ['closes a dialog opened with disableClose', 'the close button', true, [[{ changed: true }]]],
            ['leaves a dialog opened with disableClose open', 'Esc', true, []],
            ['leaves a dialog opened with disableClose open', 'a backdrop click', true, []],
        ])('%s on %s', (_case, way, openedWithDisableClose, calls) => {
            const dialogRef = fakeDialogRef({ disableClose: openedWithDisableClose });
            const fixture = withResult(dialogRef);

            closeBy(way, fixture, dialogRef);

            expect(dialogRef.close.mock.calls).toEqual(calls);
        });

        // Otherwise the CDK would close the dialog on Esc and the backdrop by itself, past `beforeClose`.
        it('holds disableClose on while it is open and puts back the opener setting when destroyed', () => {
            const dialogRef = fakeDialogRef({ disableClose: false });
            const fixture = render(dialogRef);
            expect(dialogRef.disableClose).toBe(true);

            fixture.destroy();

            expect(dialogRef.disableClose).toBe(false);
        });

        it('ignores only the backdrop with closeOnBackdrop off', () => {
            const dialogRef = fakeDialogRef();
            const fixture = withResult(dialogRef);
            fixture.componentInstance.closeOnBackdrop.set(false);
            fixture.detectChanges();

            clickBackdrop(dialogRef);
            expect(dialogRef.close).not.toHaveBeenCalled();

            pressEscape(dialogRef);
            closeButton(fixture)!.click();
            expect(closeResults(dialogRef.close)).toEqual([{ changed: true }, { changed: true }]);
        });

        it('neither asks nor closes on any of the three while close is disabled', () => {
            const dialogRef = fakeDialogRef();
            const fixture = withResult(dialogRef);
            const beforeClose = vi.fn(() => true);
            setBeforeClose(fixture, beforeClose);
            setCloseDisabled(fixture, true);

            // Call the handler directly too: a disabled native button swallows a click before it.
            closeButton(fixture)!.click();
            shellOf(fixture).close();
            pressEscape(dialogRef);
            clickBackdrop(dialogRef);

            expect(beforeClose).not.toHaveBeenCalled();
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        it.each<[string, KeyboardEventInit, boolean]>([
            ['with a modifier key', { shiftKey: true }, false],
            ['already handled inside the dialog', {}, true],
        ])('ignores Esc %s', (_case, init, handled) => {
            const dialogRef = fakeDialogRef();
            render(dialogRef);
            const event = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true, ...init });
            if (handled) event.preventDefault();

            dialogRef.keydownEvents.next(event);

            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        it('renders outside a dialog without failing on close', () => {
            const fixture = render(null);

            expect(() => closeButton(fixture)!.click()).not.toThrow();
        });
    });

    // Losing the focus on mousedown can show a field error, which moves the button away before mouseup: no click.
    // A dialog with `beforeClose` compares its values when asked, and some fields commit theirs on blur.
    describe('focus on mousedown', () => {
        const CLOSE = '[data-test="dialog-shell-close-button"] button';
        const CANCEL = '[dialogFooter="cancel"] button';
        const SAVE = '[dialogFooter=""] button';

        it.each<[string, string, string, DialogShellBeforeClose | undefined, boolean]>([
            ['keeps', 'the close button', CLOSE, undefined, true],
            ['keeps', 'Cancel', CANCEL, undefined, true],
            ['releases', 'another footer button', SAVE, undefined, false],
            ['releases', 'the close button with beforeClose', CLOSE, () => true, false],
            ['releases', 'Cancel with beforeClose', CANCEL, () => true, false],
        ])('%s the focus on %s', (_outcome, _target, selector, beforeClose, keepsFocus) => {
            const fixture = render(fakeDialogRef());
            setBeforeClose(fixture, beforeClose);
            const event = new MouseEvent('mousedown', { bubbles: true, cancelable: true });

            (fixture.nativeElement as HTMLElement).querySelector(selector)!.dispatchEvent(event);

            expect(event.defaultPrevented).toBe(keepsFocus);
        });
    });

    describe('beforeClose', () => {
        it.each<[string, DialogShellBeforeClose, unknown[]]>([
            ['true', () => true, [{ changed: true }]],
            ['a Promise of true', () => Promise.resolve(true), [{ changed: true }]],
            ['an Observable of true', () => of(true), [{ changed: true }]],
            ['false', () => false, []],
            ['a Promise of false', () => Promise.resolve(false), []],
            ['an Observable of false', () => of(false), []],
            ['an empty Observable', () => EMPTY, []],
            // The question decides the result, e.g. Save in an unsaved-changes question.
            ['a result', () => ({ result: 'saved' }), ['saved']],
            ['a Promise of a result', () => Promise.resolve({ result: 'saved' }), ['saved']],
            ['an Observable of a result', () => of({ result: null }), [null]],
        ])('asks before closing and acts on the answer %s', async (_case, answer, results) => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            fixture.componentInstance.closeResult.set({ changed: true });
            const beforeClose = vi.fn(answer);
            setBeforeClose(fixture, beforeClose);

            closeButton(fixture)!.click();
            await settle();

            expect(beforeClose).toHaveBeenCalledTimes(1);
            expect(closeResults(dialogRef.close)).toEqual(results);
        });

        it.each<[string, (dialogRef: FakeDialogRef) => void]>([
            ['Esc', (dialogRef) => pressEscape(dialogRef)],
            ['a backdrop click', (dialogRef) => clickBackdrop(dialogRef)],
        ])('asks on %s too', (_case, dismiss) => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const beforeClose = vi.fn(() => false);
            setBeforeClose(fixture, beforeClose);

            dismiss(dialogRef);

            expect(beforeClose).toHaveBeenCalledTimes(1);
            expect(dialogRef.close).not.toHaveBeenCalled();
        });

        // A second ✕ would otherwise open a second unsaved-changes prompt over the first.
        it('says it is asking, does not ask again meanwhile, and closes once on the answer', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const answer = new Subject<boolean>();
            const beforeClose = vi.fn(() => answer);
            setBeforeClose(fixture, beforeClose);

            closeButton(fixture)!.click();
            expect(shellOf(fixture).isAskingBeforeClose()).toBe(true);
            closeButton(fixture)!.click();
            pressEscape(dialogRef);
            answer.next(true);

            expect(shellOf(fixture).isAskingBeforeClose()).toBe(false);
            expect(beforeClose).toHaveBeenCalledTimes(1);
            expect(dialogRef.close).toHaveBeenCalledTimes(1);
        });

        // Otherwise one failing guard would leave ✕, Esc and the backdrop dead for good.
        it('asks again on the next close after a guard that threw', () => {
            const dialogRef = fakeDialogRef();
            const fixture = render(dialogRef);
            const beforeClose = vi
                .fn<() => boolean>()
                .mockImplementationOnce(() => {
                    throw new Error('guard failed');
                })
                .mockReturnValue(true);
            setBeforeClose(fixture, beforeClose);

            expect(() => shellOf(fixture).close()).toThrow('guard failed');
            shellOf(fixture).close();

            expect(beforeClose).toHaveBeenCalledTimes(2);
            expect(dialogRef.close).toHaveBeenCalledTimes(1);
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

            pressEscape(dialogRef);
            fixture.componentInstance.closeResult.set({ changed: true });
            fixture.detectChanges();
            answer.next(true);

            expect(closeResults(dialogRef.close)).toEqual([{ changed: true }]);
        });
    });

    it('shows no close button with showClose off', () => {
        const fixture = render(fakeDialogRef());
        fixture.componentInstance.showClose.set(false);
        fixture.detectChanges();

        expect(closeButton(fixture)).toBeNull();
    });
});
