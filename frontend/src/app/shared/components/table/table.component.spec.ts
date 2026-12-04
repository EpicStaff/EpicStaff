import { ComponentFixture, TestBed } from '@angular/core/testing';

import { AppTableComponent } from './table.component';
import { TableRow } from './table.model';

const ROWS = [
    { id: 1, name: 'alpha' },
    { id: 2, name: 'beta' },
    { id: 3, name: 'alpine' },
];

function renderSelectable(inputs: {
    initialSelectedIds: number[];
    rowSelectable?: (row: TableRow) => boolean;
    rowVisible?: (row: TableRow) => boolean;
}) {
    const fixture: ComponentFixture<AppTableComponent> = TestBed.createComponent(AppTableComponent);
    fixture.componentRef.setInput('columns', [{ key: 'name', label: 'Name' }]);
    fixture.componentRef.setInput('data', ROWS);
    fixture.componentRef.setInput('selectable', true);
    fixture.componentRef.setInput('initialSelectedIds', inputs.initialSelectedIds);
    if (inputs.rowSelectable) fixture.componentRef.setInput('rowSelectable', inputs.rowSelectable);
    if (inputs.rowVisible) fixture.componentRef.setInput('rowVisible', inputs.rowVisible);
    fixture.detectChanges();
    const emitted: unknown[][] = [];
    fixture.componentInstance.selectionChange.subscribe((rows) => emitted.push(rows.map((row) => row['id'])));
    const setRowVisible = (predicate: ((row: TableRow) => boolean) | null): void => {
        fixture.componentRef.setInput('rowVisible', predicate);
        fixture.detectChanges();
    };
    // The rows render no text without a cell template: each is read by its checkbox, in data order.
    const rowsTicked = (): boolean[] =>
        [
            ...(fixture.nativeElement as HTMLElement).querySelectorAll<HTMLInputElement>(
                '.table-body input[aria-label="Select row"]'
            ),
        ].map((box) => box.checked);
    const clickSelectAll = () => {
        (fixture.nativeElement as HTMLElement)
            .querySelector<HTMLInputElement>('input[aria-label="Select all"]')!
            .click();
        fixture.detectChanges();
    };
    return { fixture, emitted, clickSelectAll, setRowVisible, rowsTicked };
}

describe('AppTableComponent select all', () => {
    it('toggles only the selectable rows, keeping a preselected row that cannot be toggled', () => {
        // Row 1 cannot be toggled but is preselected, like the current user's own membership.
        const { emitted, clickSelectAll } = renderSelectable({
            initialSelectedIds: [1],
            rowSelectable: (row) => row['id'] !== 1,
        });

        clickSelectAll();
        expect(emitted.at(-1)).toEqual([1, 2, 3]);

        clickSelectAll();
        expect(emitted.at(-1)).toEqual([1]);
    });

    it('toggles only the visible rows, keeping the selection of the rows a filter hides', () => {
        const { emitted, clickSelectAll } = renderSelectable({
            initialSelectedIds: [2],
            rowVisible: (row) => (row['name'] as string).startsWith('al'),
        });

        clickSelectAll();
        expect(emitted.at(-1)).toEqual([1, 2, 3]);

        clickSelectAll();
        expect(emitted.at(-1)).toEqual([2]);
    });

    it('changes nothing when no row is selectable', () => {
        const { emitted, clickSelectAll } = renderSelectable({
            initialSelectedIds: [1, 2],
            rowSelectable: () => false,
        });

        clickSelectAll();

        expect(emitted.at(-1)).toEqual([1, 2]);
    });
});

describe('AppTableComponent rowVisible', () => {
    const startsWithAl = (row: TableRow): boolean => (row['name'] as string).startsWith('al');

    it('hides rejected rows without unticking them', () => {
        const { emitted, setRowVisible, rowsTicked } = renderSelectable({ initialSelectedIds: [1, 2] });
        emitted.length = 0;

        // alpha and alpine stay; beta is hidden.
        setRowVisible(startsWithAl);
        expect(rowsTicked()).toEqual([true, false]);
        expect(emitted).toEqual([]);

        setRowVisible(null);
        expect(rowsTicked()).toEqual([true, true, false]);
    });

    it('still prunes a selected row that is removed from data', () => {
        const { fixture, emitted, setRowVisible } = renderSelectable({ initialSelectedIds: [1, 2] });
        setRowVisible(startsWithAl);

        fixture.componentRef.setInput('data', [ROWS[0], ROWS[2]]);
        fixture.detectChanges();

        expect(emitted.at(-1)).toEqual([1]);
    });
});
