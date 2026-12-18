import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { RoleItemsToolbarComponent } from './role-items-toolbar.component';

// jsdom has no ResizeObserver; the button's collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Stands in for the item list or the file tree, which own the search term and what "Reset all" does. */
@Component({
    imports: [RoleItemsToolbarComponent],
    template: `
        <app-role-items-toolbar
            [(searchTerm)]="term"
            [readonly]="readonly()"
            [resetDisabled]="resetDisabled()"
            (resetAll)="resets = resets + 1"
        />
    `,
})
class ItemsViewStandInComponent {
    readonly term = signal('');
    readonly readonly = signal(false);
    readonly resetDisabled = signal(false);
    resets = 0;
}

describe('RoleItemsToolbarComponent', () => {
    let fixture: ComponentFixture<ItemsViewStandInComponent>;
    let host: ItemsViewStandInComponent;

    beforeEach(() => {
        vi.stubGlobal('ResizeObserver', ResizeObserverStub);
        fixture = TestBed.createComponent(ItemsViewStandInComponent);
        host = fixture.componentInstance;
    });
    afterEach(() => vi.unstubAllGlobals());

    const element = (): HTMLElement => fixture.nativeElement as HTMLElement;
    const searchBox = (): HTMLInputElement => element().querySelector<HTMLInputElement>('app-search input')!;
    const resetButton = (): HTMLButtonElement | undefined =>
        Array.from(element().querySelectorAll<HTMLButtonElement>('button')).find(
            (button) => button.textContent?.trim() === 'Reset all to default'
        );

    it('keeps the search term in step with its owner, both ways', async () => {
        fixture.detectChanges();

        searchBox().value = 'pay';
        searchBox().dispatchEvent(new Event('input'));
        fixture.detectChanges();
        expect(host.term()).toBe('pay');

        host.term.set('bill');
        fixture.detectChanges();
        await fixture.whenStable();
        expect(searchBox().value).toBe('bill');
    });

    it('asks for a reset of every item with "Reset all to default"', () => {
        fixture.detectChanges();

        resetButton()!.click();

        expect(host.resets).toBe(1);
    });

    it('greys "Reset all to default" with resetDisabled, and a click then asks for nothing', () => {
        host.resetDisabled.set(true);
        fixture.detectChanges();

        const button = resetButton()!;
        expect(button.disabled).toBe(true);
        button.click();
        expect(host.resets).toBe(0);
    });

    it('has no "Reset all to default" when read-only, and keeps the search', () => {
        host.readonly.set(true);
        fixture.detectChanges();

        expect(resetButton()).toBeUndefined();
        expect(searchBox()).not.toBeNull();
    });
});
