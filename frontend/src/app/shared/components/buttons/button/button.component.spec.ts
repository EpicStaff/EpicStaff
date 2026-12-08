import { Component, signal } from '@angular/core';
import { TestBed } from '@angular/core/testing';

import { ButtonComponent } from './button.component';

// jsdom has no ResizeObserver; the collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Uses the button as its consumers do: a `(click)` on the host element. */
@Component({
    imports: [ButtonComponent],
    template: `<app-button
        [ariaDisabled]="isAriaDisabled()"
        (click)="hostClicks.set(hostClicks() + 1)"
        >Save</app-button
    >`,
})
class ButtonHostComponent {
    readonly isAriaDisabled = signal(true);
    readonly hostClicks = signal(0);
}

describe('ButtonComponent', () => {
    beforeEach(() => vi.stubGlobal('ResizeObserver', ResizeObserverStub));

    afterEach(() => vi.unstubAllGlobals());

    it("runs the host's click action only while not aria-disabled", () => {
        const fixture = TestBed.createComponent(ButtonHostComponent);
        fixture.detectChanges();
        const button = (fixture.nativeElement as HTMLElement).querySelector('button') as HTMLButtonElement;

        button.click();
        expect(fixture.componentInstance.hostClicks()).toBe(0);

        fixture.componentInstance.isAriaDisabled.set(false);
        fixture.detectChanges();
        button.click();
        expect(fixture.componentInstance.hostClicks()).toBe(1);
    });
});
