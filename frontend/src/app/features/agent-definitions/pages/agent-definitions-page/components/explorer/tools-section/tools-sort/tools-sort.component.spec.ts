import { OverlayContainer } from '@angular/cdk/overlay';
import { signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';

import { ToolSortOrder } from '../../../../../../../tools/models/tool-filter.model';
import { ExplorerToolsStore } from '../../../../../../services/explorer-tools-store.service';
import { ToolsSortComponent } from './tools-sort.component';

function render(): {
    fixture: ComponentFixture<ToolsSortComponent>;
    sortOrder: ReturnType<typeof signal<ToolSortOrder>>;
    open: () => HTMLButtonElement[];
} {
    const sortOrder = signal<ToolSortOrder>('default');
    TestBed.configureTestingModule({ providers: [{ provide: ExplorerToolsStore, useValue: { sortOrder } }] });
    const fixture = TestBed.createComponent(ToolsSortComponent);
    fixture.detectChanges();
    const overlay = TestBed.inject(OverlayContainer).getContainerElement();
    const open = () => {
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>('.tools-sort__trigger')!.click();
        fixture.detectChanges();
        return Array.from(overlay.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]'));
    };
    return { fixture, sortOrder, open };
}

const pick = (fixture: ComponentFixture<ToolsSortComponent>, items: HTMLButtonElement[], label: string) => {
    items.find((item) => item.textContent?.trim() === label)!.click();
    fixture.detectChanges();
};

describe('ToolsSortComponent', () => {
    it('lists "Type" first, checked while the order is the default one', () => {
        const { open } = render();

        const [first] = open();

        expect([first.textContent?.trim(), first.getAttribute('aria-checked')]).toEqual(['Type', 'true']);
    });

    it('sorts by the picked order, and goes back to the default order when it is picked again', () => {
        const { fixture, sortOrder, open } = render();

        pick(fixture, open(), 'Name A to Z');
        expect(sortOrder()).toBe('name_asc');

        pick(fixture, open(), 'Name A to Z');
        expect(sortOrder()).toBe('default');
    });
});
