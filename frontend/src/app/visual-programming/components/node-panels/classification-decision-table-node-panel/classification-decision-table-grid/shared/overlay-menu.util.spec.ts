import { Overlay } from '@angular/cdk/overlay';
import { Component, ElementRef, inject, TemplateRef, viewChild, ViewContainerRef } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { OverlayMenuController } from './overlay-menu.util';

/** A menu trigger and a text field inside a modal dialog. */
@Component({
    template: `
        <div
            aria-modal="true"
            data-test="dialog"
        >
            <button
                #trigger
                type="button"
            >
                Options
            </button>
            <input
                #field
                aria-label="Search"
            />
        </div>
        <ng-template #menu>
            <button
                type="button"
                data-test="menu-item"
            >
                Explain
            </button>
        </ng-template>
    `,
})
class HostComponent {
    readonly controller = new OverlayMenuController(inject(Overlay), inject(ViewContainerRef));
    readonly trigger = viewChild.required<ElementRef<HTMLButtonElement>>('trigger');
    readonly field = viewChild.required<ElementRef<HTMLInputElement>>('field');
    readonly menu = viewChild.required<TemplateRef<unknown>>('menu');
}

describe('OverlayMenuController', () => {
    let fixture: ComponentFixture<HostComponent>;
    let host: HostComponent;

    beforeEach(() => {
        fixture = TestBed.createComponent(HostComponent);
        fixture.detectChanges();
        host = fixture.componentInstance;
    });

    afterEach(() => host.controller.dispose());

    function open(returnFocusTo?: () => HTMLElement, hasBackdrop = true): void {
        host.controller.open(host.trigger().nativeElement, host.menu(), { returnFocusTo, hasBackdrop });
        fixture.detectChanges();
    }

    /** A real click: CDK tells an outside click from the pointerdown that starts it. */
    function clickOutside(target: HTMLElement): void {
        target.dispatchEvent(new MouseEvent('pointerdown', { bubbles: true }));
        target.click();
    }

    function dialog(): HTMLElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>('[data-test="dialog"]')!;
    }

    function menuItem(): HTMLButtonElement {
        return document.querySelector<HTMLButtonElement>('[data-test="menu-item"]')!;
    }

    function ownedIds(): string[] {
        return (dialog().getAttribute('aria-owns') ?? '').split(' ').filter(Boolean);
    }

    // A modal dialog hides everything outside it from screen readers, the pane included, unless it owns the pane.
    it("puts its pane in the modal dialog's aria-owns while open, and takes it out on close", () => {
        open();
        const paneId = menuItem().closest('.cdk-overlay-pane')!.id;

        expect(ownedIds()).toEqual([paneId]);

        host.controller.close();

        expect(ownedIds()).toEqual([]);
    });

    // The focus goes back to `returnFocusTo` only when the pane took it with it; a click that moved it elsewhere wins.
    describe.each<[string, boolean, (host: HostComponent) => void]>([
        ['a backdrop click', true, () => document.querySelector<HTMLElement>('.cdk-overlay-backdrop')!.click()],
        // Without a backdrop the content behind stays clickable, so the click that closes the menu reaches its target.
        ['an outside click without a backdrop', false, (current) => clickOutside(current.field().nativeElement)],
    ])('%s', (_closer, hasBackdrop, clickAway) => {
        it.each<[string, (host: HostComponent) => void, (host: HostComponent) => HTMLElement]>([
            ['inside the menu', () => menuItem().focus(), (current) => current.trigger().nativeElement],
            [
                'lost to the page',
                () => (document.activeElement as HTMLElement | null)?.blur(),
                (current) => current.trigger().nativeElement,
            ],
            [
                'on a field outside the menu',
                (current) => current.field().nativeElement.focus(),
                (current) => current.field().nativeElement,
            ],
        ])('with the focus %s closes the menu and leaves the focus where it belongs', (_case, placeFocus, expected) => {
            open(() => host.trigger().nativeElement, hasBackdrop);
            placeFocus(host);

            clickAway(host);
            fixture.detectChanges();

            expect(host.controller.isOpen()).toBe(false);
            expect(document.activeElement).toBe(expected(host));
        });
    });

    // Its trigger toggles it from its own click handler, which must still find it open.
    it('stays open on a click on its anchor when it has no backdrop', () => {
        open(undefined, false);

        clickOutside(host.trigger().nativeElement);

        expect(host.controller.isOpen()).toBe(true);
    });

    // On destroy the view the focus would go back to goes too.
    it('moves no focus when disposed', () => {
        open(() => host.trigger().nativeElement);
        menuItem().focus();

        host.controller.dispose();

        expect(host.controller.isOpen()).toBe(false);
        expect(document.activeElement).not.toBe(host.trigger().nativeElement);
    });
});
