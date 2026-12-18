import { LiveAnnouncer } from '@angular/cdk/a11y';
import { CdkDrag, CdkDropList } from '@angular/cdk/drag-drop';
import { Component, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';

import { ExplorerSectionId } from '../../../../../models/explorer.model';
import { BranchesFilterComponent, ExplorerSectionMove } from './branches-filter.component';

/** The explorer's side: the shown sections and their order, with every move applied as the store applies it. */
@Component({
    imports: [BranchesFilterComponent],
    template: `
        <app-branches-filter
            [selected]="selected()"
            [order]="order()"
            (selectedChange)="selected.set($event)"
            (move)="onMove($event)"
        />
    `,
})
class ExplorerHostComponent {
    readonly selected = signal<Set<ExplorerSectionId>>(new Set(['agents', 'surfaces', 'tools']));
    readonly order = signal<ExplorerSectionId[]>(['agents', 'surfaces', 'tools']);

    onMove({ id, index }: ExplorerSectionMove): void {
        const next = this.order().filter((sectionId) => sectionId !== id);
        next.splice(index, 0, id);
        this.order.set(next);
    }
}

function render(): {
    fixture: ComponentFixture<ExplorerHostComponent>;
    announce: ReturnType<typeof vi.fn>;
    row: (id: ExplorerSectionId) => HTMLButtonElement;
} {
    const announce = vi.fn();
    TestBed.configureTestingModule({ providers: [{ provide: LiveAnnouncer, useValue: { announce } }] });
    const fixture = TestBed.createComponent(ExplorerHostComponent);
    fixture.autoDetectChanges();
    const row = (id: ExplorerSectionId) =>
        (fixture.nativeElement as HTMLElement).querySelector<HTMLButtonElement>(`[data-section-id="${id}"]`)!;
    return { fixture, announce, row };
}

const rowOrder = (fixture: ComponentFixture<ExplorerHostComponent>): (string | undefined)[] =>
    Array.from((fixture.nativeElement as HTMLElement).querySelectorAll<HTMLElement>('[data-section-id]')).map(
        (row) => row.dataset['sectionId']
    );

describe('BranchesFilterComponent', () => {
    it('shows or hides a section as soon as its row is ticked; Agents always stays', async () => {
        const { fixture, row } = render();

        row('tools').click();
        row('agents').click();
        await fixture.whenStable();

        expect([...fixture.componentInstance.selected()]).toEqual(['agents', 'surfaces']);
        expect(row('tools').getAttribute('aria-checked')).toBe('false');
    });

    it('lets every row but Agents be dragged, and drops nothing above Agents', () => {
        const { fixture } = render();

        const draggable = fixture.debugElement
            .queryAll(By.directive(CdkDrag))
            .map((row) => [
                (row.nativeElement as HTMLElement).dataset['sectionId'],
                !row.injector.get(CdkDrag).disabled,
            ]);
        const dropList = fixture.debugElement.query(By.directive(CdkDropList)).injector.get(CdkDropList);
        const drag = fixture.debugElement.queryAll(By.directive(CdkDrag))[2].injector.get(CdkDrag);

        expect(draggable).toEqual([
            ['agents', false],
            ['surfaces', true],
            ['tools', true],
        ]);
        expect([0, 1, 2].map((index) => dropList.sortPredicate(index, drag, dropList))).toEqual([false, true, true]);
    });

    it('moves the focused row with Alt+ArrowUp, announces its new place and keeps the focus on it', async () => {
        const { fixture, announce, row } = render();
        row('tools').focus();

        row('tools').dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowUp', altKey: true, bubbles: true }));
        await fixture.whenStable();

        expect(rowOrder(fixture)).toEqual(['agents', 'tools', 'surfaces']);
        expect(announce).toHaveBeenCalledTimes(1);
        expect(announce.mock.calls[0][0]).toContain('2 of 3');
        expect(document.activeElement).toBe(row('tools'));
    });

    it.each<[string, ExplorerSectionId, string]>([
        ['moves nothing above Agents', 'surfaces', 'ArrowUp'],
        ['moves nothing past the last row', 'tools', 'ArrowDown'],
        ['never moves Agents', 'agents', 'ArrowDown'],
    ])('%s', async (_case, id, key) => {
        const { fixture, announce, row } = render();

        row(id).dispatchEvent(new KeyboardEvent('keydown', { key, altKey: true, bubbles: true }));
        await fixture.whenStable();

        expect(rowOrder(fixture)).toEqual(['agents', 'surfaces', 'tools']);
        expect(announce).not.toHaveBeenCalled();
    });
});
