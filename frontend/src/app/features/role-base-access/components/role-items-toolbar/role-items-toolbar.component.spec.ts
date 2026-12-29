import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { RoleItemsToolbarComponent } from './role-items-toolbar.component';

// jsdom has no ResizeObserver; the button's collapse-on-overflow directive only needs it to exist.
class ResizeObserverStub {
    observe(): void {}
    unobserve(): void {}
    disconnect(): void {}
}

/** Stands in for the item list or the file tree, which own the search term. */
@Component({
    imports: [RoleItemsToolbarComponent],
    template: ` <app-role-items-toolbar [(searchTerm)]="term" /> `,
})
class ItemsViewStandInComponent {
    readonly term = signal('');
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
});
