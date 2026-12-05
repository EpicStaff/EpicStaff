import { OverlayContainer } from '@angular/cdk/overlay';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { BulkSelectDropdownComponent } from './bulk-select-dropdown.component';

/** Stands in for a list page: owns select mode and the selection, as the flows, versions and LLM pages do. */
@Component({
    imports: [BulkSelectDropdownComponent],
    template: `
        <app-bulk-select-dropdown
            [selectMode]="selectMode()"
            [selectedCount]="selectedCount()"
            [allSelected]="allSelected()"
            [menu]="menu()"
            [toggleWhenEmpty]="toggleWhenEmpty()"
            (selectModeEntered)="onSelectModeEntered()"
            (selectAllToggled)="onSelectAllToggled()"
            (cleared)="onCleared()"
            (selectionCleared)="onSelectionCleared()"
        />
    `,
})
class ListHostComponent {
    readonly selectMode = signal(false);
    readonly selectedCount = signal(0);
    readonly allSelected = signal(false);
    readonly menu = signal<'toggle-all' | 'select-clear'>('toggle-all');
    readonly toggleWhenEmpty = signal(false);
    selectModeEnteredCount = 0;
    selectAllToggledCount = 0;
    clearedCount = 0;
    selectionClearedCount = 0;

    onSelectionCleared(): void {
        this.selectionClearedCount += 1;
        this.selectedCount.set(0);
    }

    onSelectModeEntered(): void {
        this.selectModeEnteredCount += 1;
        this.selectMode.set(true);
    }

    onSelectAllToggled(): void {
        this.selectAllToggledCount += 1;
    }

    onCleared(): void {
        this.clearedCount += 1;
        this.selectMode.set(false);
        this.selectedCount.set(0);
    }
}

interface Rendered {
    fixture: ComponentFixture<ListHostComponent>;
    host: ListHostComponent;
    element: HTMLElement;
    overlay: HTMLElement;
}

function render(): Rendered {
    const fixture = TestBed.createComponent(ListHostComponent);
    fixture.detectChanges();
    return {
        fixture,
        host: fixture.componentInstance,
        element: fixture.nativeElement as HTMLElement,
        overlay: TestBed.inject(OverlayContainer).getContainerElement(),
    };
}

function mainButton(element: HTMLElement): HTMLButtonElement {
    return element.querySelector<HTMLButtonElement>('.bulk-select__main')!;
}

describe('BulkSelectDropdownComponent', () => {
    it('enters select mode, reports "Select all", and leaves select mode clearing the selection with the ×', () => {
        const { fixture, host, element, overlay } = render();

        mainButton(element).click();
        fixture.detectChanges();
        expect(host.selectMode()).toBe(true);

        overlay.querySelector<HTMLButtonElement>('[role="menuitem"]')!.click();
        fixture.detectChanges();
        expect(host.selectAllToggledCount).toBe(1);

        host.selectedCount.set(2);
        fixture.detectChanges();
        element.querySelector<HTMLButtonElement>('.bulk-select__clear')!.click();
        fixture.detectChanges();

        expect(host.clearedCount).toBe(1);
        expect(host.selectMode()).toBe(false);
        expect(host.selectedCount()).toBe(0);
    });

    it('with toggleWhenEmpty, enters select mode on "Select" and leaves it, clearing the selection, on a second click', () => {
        const { fixture, host, element, overlay } = render();
        host.toggleWhenEmpty.set(true);
        fixture.detectChanges();

        mainButton(element).click();
        fixture.detectChanges();
        expect(host.selectMode()).toBe(true);
        expect(overlay.querySelector('[role="menuitem"]')).toBeNull();

        mainButton(element).click();
        fixture.detectChanges();
        expect(host.selectMode()).toBe(false);
        expect(host.clearedCount).toBe(1);
    });

    describe('menu="select-clear"', () => {
        function openSelectClearMenu(allSelected: boolean): Rendered {
            const rendered = render();
            const { fixture, host, element } = rendered;
            host.menu.set('select-clear');
            host.toggleWhenEmpty.set(true);
            host.selectMode.set(true);
            host.selectedCount.set(1);
            host.allSelected.set(allSelected);
            fixture.detectChanges();
            mainButton(element).click();
            fixture.detectChanges();
            return rendered;
        }

        function menuItems(overlay: HTMLElement): HTMLButtonElement[] {
            return Array.from(overlay.querySelectorAll<HTMLButtonElement>('.bulk-select-menu__item'));
        }

        it('does not report "Select all" once everything is selected', () => {
            const { host, fixture, overlay } = openSelectClearMenu(true);

            menuItems(overlay)[0].click();
            fixture.detectChanges();

            expect(host.selectAllToggledCount).toBe(0);
        });

        it('clears the selection with "Clear selection" but keeps select mode', () => {
            const { host, fixture, overlay } = openSelectClearMenu(false);

            menuItems(overlay)[1].click();
            fixture.detectChanges();

            expect(host.selectionClearedCount).toBe(1);
            expect(host.clearedCount).toBe(0);
            expect(host.selectMode()).toBe(true);
            expect(host.selectedCount()).toBe(0);
        });
    });
});
