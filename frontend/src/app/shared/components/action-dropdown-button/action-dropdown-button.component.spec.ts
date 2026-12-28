import { OverlayContainer } from '@angular/cdk/overlay';
import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ActionDropdownButtonComponent, ActionDropdownItem } from './action-dropdown-button.component';

const ITEMS: ActionDropdownItem[] = [
    { label: 'Export', value: 'export' },
    { label: 'Duplicate', value: 'duplicate' },
];

@Component({
    imports: [ActionDropdownButtonComponent],
    template: `
        <app-action-dropdown-button
            label="Save"
            [items]="items"
            (itemClick)="picked.push($event.value)"
        />
    `,
})
class ActionDropdownHostComponent {
    items = ITEMS;
    picked: string[] = [];
}

describe('ActionDropdownButtonComponent focus when the menu closes', () => {
    let fixture: ComponentFixture<ActionDropdownHostComponent>;

    function chevron(): HTMLButtonElement {
        return (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('button[aria-expanded]')!;
    }

    function menuItems(): HTMLButtonElement[] {
        const overlay = TestBed.inject(OverlayContainer).getContainerElement();
        return Array.from(overlay.querySelectorAll<HTMLButtonElement>('.action-dropdown-panel__item'));
    }

    /** A real click focuses the chevron before it opens the menu. */
    function openMenu(): void {
        fixture = TestBed.createComponent(ActionDropdownHostComponent);
        fixture.detectChanges();
        chevron().focus();
        chevron().click();
        fixture.detectChanges();
    }

    it('emits the picked item, closes the menu and gives the focus back to the chevron', () => {
        openMenu();
        const duplicate = menuItems()[1];

        // A real click focuses the item first.
        duplicate.focus();
        duplicate.click();
        fixture.detectChanges();

        expect(fixture.componentInstance.picked).toEqual(['duplicate']);
        expect(menuItems()).toEqual([]);
        expect(document.activeElement).toBe(chevron());
    });

    it('closes the menu on Escape and gives the focus back to the chevron', () => {
        openMenu();
        menuItems()[0].focus();

        // As a browser sends it: the CDK overlay reads `keyCode`, the menu reads `key`.
        document.body.dispatchEvent(
            new KeyboardEvent('keydown', { key: 'Escape', keyCode: 27, bubbles: true, cancelable: true })
        );
        fixture.detectChanges();

        expect(menuItems()).toEqual([]);
        expect(document.activeElement).toBe(chevron());
    });

    it('closes the menu on a click outside it and gives the focus back to the chevron', () => {
        openMenu();
        menuItems()[0].focus();
        expect(menuItems()).toHaveLength(2);

        // A click outside lands on the transparent backdrop; pressing it takes the focus off the menu first.
        (document.activeElement as HTMLElement).blur();
        TestBed.inject(OverlayContainer)
            .getContainerElement()
            .querySelector<HTMLElement>('.cdk-overlay-backdrop')!
            .click();
        fixture.detectChanges();

        expect(menuItems()).toEqual([]);
        expect(document.activeElement).toBe(chevron());
    });
});
