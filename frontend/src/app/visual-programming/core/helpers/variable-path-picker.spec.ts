import { Component, getDebugNode, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatTooltip } from '@angular/material/tooltip';

import { PickerItem } from '../../components/input-map/var-picker-flat.component';
import {
    buildVariablePickerItems,
    VariablePathPicker,
    VariablePathPickerRows,
    withoutUsedPaths,
} from './variable-path-picker';

const STATE = { variables: { user: { id: 1, tags: ['a'] }, plan: 'free' } };

// Stands in for the Input List: rows whose value inputs call the picker the way input-map's template does.
@Component({
    template: `
        @for (value of values(); track $index) {
            <input
                class="row-value"
                [value]="value"
                (focus)="picker.onFocus($index, $event)"
                (input)="picker.onInput($index, $event)"
                [attr.aria-controls]="picker.listboxIdFor($index)"
                [attr.aria-activedescendant]="picker.activeDescendantFor($index)"
                (keydown)="picker.onKeydown($index, $event)"
                (blur)="picker.onBlur($index, $event)"
            />
        }
        <button
            type="button"
            class="outside"
        >
            Outside
        </button>
    `,
})
class RowsHostComponent {
    readonly values = signal(['variables.', 'variables.']);
    items: PickerItem[] = buildVariablePickerItems(STATE);
    readonly inserted: [number, string][] = [];
    readonly rows: VariablePathPickerRows = {
        itemsFor: () => this.items,
        insert: (rowIndex: number, path: string): void => {
            this.inserted.push([rowIndex, path]);
        },
    };
    readonly picker = new VariablePathPicker(this.rows);
}

// The same rows inside a modal dialog, which hides from screen readers whatever it does not own.
@Component({
    template: `
        <div
            aria-modal="true"
            data-test="dialog"
        >
            <input
                class="row-value"
                value="variables."
                (focus)="picker.onFocus(0, $event)"
                (input)="picker.onInput(0, $event)"
                (keydown)="picker.onKeydown(0, $event)"
                (blur)="picker.onBlur(0, $event)"
            />
        </div>
    `,
})
class ModalRowsHostComponent {
    readonly rows: VariablePathPickerRows = {
        itemsFor: () => buildVariablePickerItems(STATE),
        insert: (): void => {},
    };
    readonly picker = new VariablePathPicker(this.rows);
}

describe('buildVariablePickerItems', () => {
    it('lists every variable path, each parent first, tagged and indented by depth', () => {
        expect(buildVariablePickerItems(STATE)).toEqual([
            {
                tag: 'obj',
                label: 'user',
                displayLabel: 'user',
                depth: 0,
                fullPath: 'variables.user',
                isArrayItem: false,
            },
            {
                tag: 'var',
                label: 'user.id',
                displayLabel: 'id',
                depth: 1,
                fullPath: 'variables.user.id',
                isArrayItem: false,
            },
            {
                tag: 'obj',
                label: 'user.tags',
                displayLabel: 'tags',
                depth: 1,
                fullPath: 'variables.user.tags',
                isArrayItem: false,
            },
            {
                tag: 'var',
                label: 'user.tags[0]',
                displayLabel: '0',
                depth: 2,
                fullPath: 'variables.user.tags[0]',
                isArrayItem: true,
            },
            {
                tag: 'var',
                label: 'plan',
                displayLabel: 'plan',
                depth: 0,
                fullPath: 'variables.plan',
                isArrayItem: false,
            },
        ]);
    });
});

describe('withoutUsedPaths', () => {
    const paths = (items: PickerItem[]): [string, boolean][] =>
        items.map((item) => [item.fullPath, item.disabled ?? false]);

    it('drops used variables, keeping a used parent disabled only while something under it is still offered', () => {
        expect(
            paths(
                withoutUsedPaths(
                    buildVariablePickerItems(STATE),
                    new Set(['variables.plan', 'variables.user', 'variables.user.tags'])
                )
            )
        ).toEqual([
            ['variables.user', true],
            ['variables.user.id', false],
            ['variables.user.tags', true],
            ['variables.user.tags[0]', false],
        ]);

        const used = new Set(['variables.user', 'variables.user.id', 'variables.user.tags', 'variables.user.tags[0]']);
        expect(paths(withoutUsedPaths(buildVariablePickerItems(STATE), used))).toEqual([['variables.plan', false]]);
    });
});

describe('VariablePathPicker', () => {
    let fixture: ComponentFixture<RowsHostComponent>;
    let host: RowsHostComponent;

    const input = (row: number): HTMLInputElement => fixture.nativeElement.querySelectorAll('.row-value')[row];
    // A row's full variable path, shown in its tooltip.
    const fullPath = (item: Element): string => getDebugNode(item)!.injector.get(MatTooltip).message;
    const listed = (): string[] =>
        Array.from(document.querySelectorAll<HTMLElement>('app-var-picker-flat .vpf-item'), fullPath);
    const type = (row: number, text: string): void => {
        input(row).value = text;
        input(row).dispatchEvent(new Event('input'));
        fixture.detectChanges();
    };

    beforeEach(() => {
        fixture = TestBed.createComponent(RowsHostComponent);
        host = fixture.componentInstance;
        fixture.detectChanges();
    });

    afterEach(() => fixture.destroy());

    it('puts the clicked path into the row it is open for, and never a path another row uses', () => {
        type(1, 'variables.pl');
        document.querySelector<HTMLElement>('.vpf-item')!.click();
        fixture.detectChanges();

        expect(host.inserted).toEqual([[1, 'variables.plan']]);
        expect(listed()).toEqual([]);

        host.items = withoutUsedPaths(buildVariablePickerItems(STATE), new Set(['variables.user']));
        type(0, 'variables.us');
        document.querySelector<HTMLElement>('.vpf-item:disabled')!.click();
        fixture.detectChanges();

        expect(host.inserted).toEqual([[1, 'variables.plan']]);
    });

    // The flow state a developer reported repeated `test` suggestions with: an object named as the one it sits in.
    const NESTED_STATE = { variables: { number: 0, test: { test: { a: 10 } } } };

    it.each<[string, Record<string, unknown>, string, string[]]>([
        [
            'filters top-level variables by what follows the prefix, ignoring case',
            STATE,
            'variables.US',
            ['variables.user'],
        ],
        ['scopes into an object after a dot', STATE, 'variables.user.', ['variables.user.id', 'variables.user.tags']],
        ['scopes into a list after a bracket', STATE, 'variables.user.tags[', ['variables.user.tags[0]']],
        [
            'lists only direct children, not the typed path itself',
            NESTED_STATE,
            'variables.test.',
            ['variables.test.test'],
        ],
        [
            'lists only direct children, not grandchildren',
            NESTED_STATE,
            'variables.test.test.',
            ['variables.test.test.a'],
        ],
        [
            'filters the direct children by what follows the path',
            NESTED_STATE,
            'variables.test.te',
            ['variables.test.test'],
        ],
        ['lists nothing when no direct child matches', NESTED_STATE, 'variables.test.x', []],
    ])('%s', (_case, state, typed, expected) => {
        host.items = buildVariablePickerItems(state);

        type(0, typed);

        expect(listed()).toEqual(expected);
    });

    it('filters on the path pathOf finds in the value, when the rows give one', () => {
        host.rows.pathOf = (value: string) => value.split('|')[0];

        type(0, 'variables.pl|0');

        expect(listed()).toEqual(['variables.plan']);
    });
});

describe('VariablePathPicker in a modal dialog', () => {
    let fixture: ComponentFixture<ModalRowsHostComponent>;

    beforeEach(() => {
        fixture = TestBed.createComponent(ModalRowsHostComponent);
        fixture.detectChanges();
    });

    afterEach(() => fixture.destroy());

    function ownedIds(): string[] {
        const dialog = (fixture.nativeElement as HTMLElement).querySelector('[data-test="dialog"]')!;
        return (dialog.getAttribute('aria-owns') ?? '').split(' ').filter(Boolean);
    }

    it("puts the list's pane in the dialog's aria-owns while the list is open", () => {
        const input = (fixture.nativeElement as HTMLElement).querySelector<HTMLInputElement>('.row-value')!;
        input.value = 'variables.pl';
        input.dispatchEvent(new Event('input'));
        fixture.detectChanges();
        const pane = document.querySelector('app-var-picker-flat')!.closest('.cdk-overlay-pane')!;

        expect(ownedIds()).toEqual([pane.id]);

        document.querySelector<HTMLElement>('.vpf-item')!.click();
        fixture.detectChanges();

        expect(ownedIds()).toEqual([]);
    });
});
