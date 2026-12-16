import { TestBed } from '@angular/core/testing';

import { DynamicTableComponent } from './dynamic-table.component';
import { TableColumnDef } from './dynamic-table.models';

const COLUMNS: TableColumnDef[] = [
    { key: 'name', header: 'Name', type: 'input' },
    { key: 'required', header: 'Required', type: 'checkbox' },
];

describe('DynamicTableComponent read-only checkbox cells', () => {
    it('shows a dash for an unticked cell and a disabled ticked box for a ticked one', () => {
        const fixture = TestBed.createComponent(DynamicTableComponent);
        fixture.componentRef.setInput('title', 'Variables');
        fixture.componentRef.setInput('columnDefs', COLUMNS);
        fixture.componentRef.setInput('initialRows', [
            { name: 'limit', required: true },
            { name: 'region', required: false },
        ]);
        fixture.componentRef.setInput('readOnly', true);
        fixture.detectChanges();

        const cells = Array.from((fixture.nativeElement as HTMLElement).querySelectorAll('.dt__cell-checkbox')).map(
            (cell) => {
                const box = cell.querySelector<HTMLInputElement>('input[type="checkbox"]');
                return box ? { checked: box.checked, disabled: box.disabled } : cell.textContent?.trim();
            }
        );
        expect(cells).toEqual([{ checked: true, disabled: true }, '—']);
    });
});

// jsdom lays nothing out, so the header text width and the cell padding are stubbed: "Required" measures 60px and a
// header cell has 8px padding each side, which fits the column to 8 + 60 + 8, plus the one pixel kept for rounding.
describe('DynamicTableComponent fitHeader column', () => {
    const FIT_COLUMNS: TableColumnDef[] = [
        { key: 'name', header: 'Name', type: 'input', width: '200px' },
        { key: 'required', header: 'Required', type: 'checkbox', width: '40px', fitHeader: true },
    ];
    const FITTED_WIDTH = '77px';

    beforeEach(() => {
        vi.spyOn(Element.prototype, 'getClientRects').mockReturnValue([{}] as unknown as DOMRectList);
        Object.defineProperty(HTMLElement.prototype, 'scrollWidth', {
            configurable: true,
            get(this: HTMLElement) {
                return this.classList.contains('dt__th-header') && this.textContent?.trim() === 'Required' ? 60 : 0;
            },
        });
        const realGetComputedStyle = window.getComputedStyle.bind(window);
        vi.spyOn(window, 'getComputedStyle').mockImplementation((element: Element) =>
            element.classList.contains('dt__th')
                ? ({ paddingLeft: '8px', paddingRight: '8px', columnGap: '0px' } as CSSStyleDeclaration)
                : realGetComputedStyle(element)
        );
    });

    afterEach(() => {
        vi.restoreAllMocks();
        Reflect.deleteProperty(HTMLElement.prototype, 'scrollWidth');
    });

    async function render() {
        const fixture = TestBed.createComponent(DynamicTableComponent);
        fixture.componentRef.setInput('title', 'Variables');
        fixture.componentRef.setInput('columnDefs', FIT_COLUMNS);
        fixture.componentRef.setInput('allowColumnDrag', false);
        fixture.componentRef.setInput('initialRows', [{ name: 'limit', required: true }]);
        fixture.autoDetectChanges();
        await fixture.whenStable();
        const header = (key: string) =>
            (fixture.nativeElement as HTMLElement).querySelector<HTMLElement>(`th[data-col-key="${key}"]`)!;
        return { fixture, header };
    }

    it('sizes the column to its header, leaving other columns at their width', async () => {
        const { header } = await render();

        expect([header('required').style.width, header('name').style.width]).toEqual([FITTED_WIDTH, '200px']);
    });

    it('keeps a width set by hand, and measures again when the columns change', async () => {
        const { fixture, header } = await render();

        header('required')
            .querySelector('.dt__col-resize-handle')!
            .dispatchEvent(new MouseEvent('mousedown', { clientX: 100, bubbles: true }));
        document.dispatchEvent(new MouseEvent('mousemove', { clientX: 130 }));
        document.dispatchEvent(new MouseEvent('mouseup'));
        await fixture.whenStable();
        fixture.componentRef.setInput('title', 'Inputs');
        await fixture.whenStable();
        expect(header('required').style.width).toBe('107px');

        fixture.componentRef.setInput('columnDefs', [...FIT_COLUMNS]);
        await fixture.whenStable();
        expect(header('required').style.width).toBe(FITTED_WIDTH);
    });
});
